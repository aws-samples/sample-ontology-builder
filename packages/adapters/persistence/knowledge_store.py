"""Knowledge versions and the active pointer in DynamoDB: the KnowledgeRepository of
application.knowledge.knowledge_store."""

import builtins
import json
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from adapters.persistence.source_epoch import check, conflicted, epoch_key
from application.knowledge.change_store import rejection_key
from application.knowledge.knowledge_store import KnowledgeVersion, VersionConflict, log

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "DynamoKnowledgeRepository": ("answerer", "api", "steward", "worker", "mcp"),
}


class DynamoKnowledgeRepository:
    """PK PROJECT#{p}: SK KNOWLEDGE#v{n} per version, SK KNOWLEDGE#active the pointer."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def _get(self, project_id: str, sk: str) -> dict[str, Any] | None:
        item: dict[str, Any] | None = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": sk}, ConsistentRead=True
        ).get("Item")
        return item

    def active(self, project_id: str) -> KnowledgeVersion | None:
        pointer = self._get(project_id, "KNOWLEDGE#active")
        if not pointer:
            return None
        item = self._get(project_id, f"KNOWLEDGE#v{int(pointer['version']):06d}")
        if item is None:
            # The invariant broken (the pointer names a version not kept): said, not read
            # as a project that has no knowledge yet.
            log.error(
                "knowledge.pointer_dangling %s",
                json.dumps({"project": project_id, "version": int(pointer["version"])}),
            )
            return None
        return KnowledgeVersion.model_validate_json(item["knowledge"])

    def pointer(self, project_id: str) -> int | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": "KNOWLEDGE#active"}, ConsistentRead=True
        ).get("Item")
        return int(item["version"]) if item else None

    def activated_versions(self, project_id: str) -> set[int]:
        query: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("KNOWLEDGE#activated#"),
            "ConsistentRead": True,
        }
        found: set[int] = set()
        while True:
            page = self._table.query(**query)
            found.update(int(item["version"]) for item in page["Items"])
            if "LastEvaluatedKey" not in page:
                return found
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def _item(self, version: KnowledgeVersion) -> dict[str, Any]:
        return {
            "PK": f"PROJECT#{version.project_id}",
            "SK": f"KNOWLEDGE#v{version.version:06d}",
            "knowledge": version.model_dump_json(),
        }

    def claim(self, version: KnowledgeVersion) -> None:
        try:
            self._table.put_item(
                Item=self._item(version), ConditionExpression="attribute_not_exists(PK)"
            )
        except self._table.meta.client.exceptions.ConditionalCheckFailedException as error:
            raise VersionConflict(version.project_id) from error

    def release(self, version: KnowledgeVersion) -> None:
        self._table.delete_item(
            Key={"PK": f"PROJECT#{version.project_id}", "SK": f"KNOWLEDGE#v{version.version:06d}"}
        )

    def put_version(self, version: KnowledgeVersion) -> None:
        self._table.put_item(Item=self._item(version))

    def activate(self, version: KnowledgeVersion, replaces: int | None) -> None:
        condition = "attribute_not_exists(PK)" if replaces is None else "version = :replaces"
        values: dict[str, Any] = {":v": version.version}
        if replaces is not None:
            values[":replaces"] = replaces
        try:
            update = dict(
                Key={"PK": f"PROJECT#{version.project_id}", "SK": "KNOWLEDGE#active"},
                UpdateExpression="SET version = :v",
                ConditionExpression=condition,
                ExpressionAttributeValues=values,
            )
            guards = []
            if version.source_revision is not None:
                guards.append(check(self._table.name, version.project_id, version.source_revision))
            if version.registry_revision is not None:
                guarded: dict[str, Any] = {
                    "TableName": self._table.name,
                    "Key": {"PK": f"PROJECT#{version.project_id}", "SK": "EXPANSION#SEMANTIC"},
                    "ConditionExpression": (
                        "attribute_not_exists(PK)"
                        if version.registry_revision == 0
                        else "#revision = :revision"
                    ),
                }
                if version.registry_revision:
                    guarded.update(
                        ExpressionAttributeNames={"#revision": "revision"},
                        ExpressionAttributeValues={":revision": version.registry_revision},
                    )
                guards.append({"ConditionCheck": guarded})
            for key, revision in version.registry_guards.items():
                guards.append(
                    {
                        "ConditionCheck": {
                            "TableName": self._table.name,
                            "Key": {
                                "PK": f"PROJECT#{version.project_id}",
                                "SK": f"EXPANSION#{key}",
                            },
                            **(
                                {"ConditionExpression": "attribute_not_exists(PK)"}
                                if revision == 0
                                else {
                                    "ConditionExpression": "#revision = :revision",
                                    "ExpressionAttributeNames": {"#revision": "revision"},
                                    "ExpressionAttributeValues": {":revision": revision},
                                }
                            ),
                        }
                    }
                )
            for key, revision in version.evaluation_guards.items():
                if not key.startswith(("EVALRUN#", "EVALCASE#")) and key != "EVALMETA#references":
                    raise ValueError("Invalid evaluation publication guard")
                guards.append(
                    {
                        "ConditionCheck": {
                            "TableName": self._table.name,
                            "Key": {"PK": f"PROJECT#{version.project_id}", "SK": key},
                            **(
                                {"ConditionExpression": "attribute_not_exists(PK)"}
                                if revision == 0
                                else {
                                    "ConditionExpression": "#revision = :revision",
                                    "ExpressionAttributeNames": {"#revision": "revision"},
                                    "ExpressionAttributeValues": {":revision": revision},
                                }
                            ),
                        }
                    }
                )
            for id, body in version.document_guards.items():
                prefix = "COLLECTION_DOCUMENT" if id.startswith("bundle-document-") else "DOCUMENT"
                guards.append(
                    {
                        "ConditionCheck": {
                            "TableName": self._table.name,
                            "Key": {"PK": f"PROJECT#{version.project_id}", "SK": f"{prefix}#{id}"},
                            "ConditionExpression": (
                                "document = :body AND attribute_not_exists(withdrawn)"
                            ),
                            "ExpressionAttributeValues": {":body": body},
                        }
                    }
                )
            for scope, key in version.rejection_guards:
                guards.append(
                    {
                        "ConditionCheck": {
                            "TableName": self._table.name,
                            "Key": {
                                "PK": f"PROJECT#{version.project_id}",
                                "SK": rejection_key(scope, key),
                            },
                            "ConditionExpression": "attribute_not_exists(PK) OR active = :no",
                            "ExpressionAttributeValues": {":no": False},
                        }
                    }
                )
            # The same CAS proves both the target and the replaced pointer were
            # active. Separate receipts survive version metadata writes and rollback.
            history = {version.version}
            if replaces is not None:
                history.add(replaces)
            self._table.meta.client.transact_write_items(
                TransactItems=[
                    *guards,
                    {"Update": {"TableName": self._table.name, **update}},
                    *[
                        {
                            "Put": {
                                "TableName": self._table.name,
                                "Item": {
                                    "PK": f"PROJECT#{version.project_id}",
                                    "SK": f"KNOWLEDGE#activated#{number:06d}",
                                    "version": number,
                                },
                            }
                        }
                        for number in sorted(history)
                    ],
                ]
            )
        except ClientError as error:
            if conflicted(error):
                raise VersionConflict(version.project_id) from error
            raise

    def source_revision(self, project_id: str) -> int:
        item = self._table.get_item(Key=epoch_key(project_id), ConsistentRead=True).get("Item")
        return int(item["revision"]) if item else 0

    def get(self, project_id: str, number: int) -> KnowledgeVersion | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"KNOWLEDGE#v{number:06d}"},
            ConsistentRead=True,
        ).get("Item")
        return KnowledgeVersion.model_validate_json(item["knowledge"]) if item else None

    def list(self, project_id: str) -> builtins.list[KnowledgeVersion]:
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("KNOWLEDGE#v"),
        }
        found: builtins.list[KnowledgeVersion] = []
        while True:
            page = self._table.query(**query)
            found += [KnowledgeVersion.model_validate_json(i["knowledge"]) for i in page["Items"]]
            if "LastEvaluatedKey" not in page:
                return found
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def latest(self, project_id: str) -> KnowledgeVersion | None:
        page = self._table.query(
            ConsistentRead=True,
            KeyConditionExpression=Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("KNOWLEDGE#v"),
            ScanIndexForward=False,
            Limit=1,
        )
        items = page["Items"]
        return KnowledgeVersion.model_validate_json(items[0]["knowledge"]) if items else None
