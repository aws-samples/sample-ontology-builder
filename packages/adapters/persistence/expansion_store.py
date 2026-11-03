"""DynamoDB implementation of the bounded expansion registry transaction."""

import json
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from adapters.persistence.source_epoch import conflicted
from application.knowledge.expansion_store import ExpansionConflict, Row, validate_transaction

RUNS_AS = {
    "DynamoExpansionRepository": ("api", "worker"),
    "DynamoExpansionReader": ("api", "worker"),
}


class DynamoExpansionReader:
    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    @staticmethod
    def _key(project: str, key: str) -> dict[str, str]:
        return {"PK": f"PROJECT#{project}", "SK": f"EXPANSION#{key}"}

    @staticmethod
    def _row(item: dict[str, Any]) -> Row:
        return Row(item["SK"][len("EXPANSION#") :], int(item["revision"]), json.loads(item["body"]))

    def get(self, project: str, key: str) -> Row | None:
        result = self._table.get_item(Key=self._key(project, key), ConsistentRead=True).get("Item")
        return self._row(result) if result else None

    def page(
        self,
        project: str,
        prefix: str,
        limit: int = 50,
        after: str = "",
    ) -> tuple[list[Row], str | None]:
        if after and not after.startswith(prefix):
            raise ValueError("Cursor is outside the requested registry partition")
        args: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project}")
            & Key("SK").begins_with("EXPANSION#" + prefix),
            "ConsistentRead": True,
            "Limit": limit,
        }
        if after:
            args["ExclusiveStartKey"] = self._key(project, after)
        response = self._table.query(**args)
        cursor = response.get("LastEvaluatedKey", {}).get("SK")
        return [self._row(item) for item in response["Items"]], (
            cursor[len("EXPANSION#") :] if cursor else None
        )

    def transact(
        self,
        project: str,
        expected: dict[str, int | None],
        puts: dict[str, dict[str, Any]],
        deletes: set[str] | None = None,
        *,
        knowledge_version: int | None = None,
    ) -> None:
        raise PermissionError("Source knowledge reader cannot write")


class DynamoExpansionRepository(DynamoExpansionReader):
    def transact(
        self,
        project: str,
        expected: dict[str, int | None],
        puts: dict[str, dict[str, Any]],
        deletes: set[str] | None = None,
        *,
        knowledge_version: int | None = None,
    ) -> None:
        validate_transaction(expected, puts, deletes)
        operations = []
        if knowledge_version is not None:
            if len(expected) >= 25:
                raise ValueError("A guarded registry transaction needs room for its version check")
            operations.append(
                {
                    "ConditionCheck": {
                        "TableName": self._table.name,
                        "Key": {"PK": f"PROJECT#{project}", "SK": "KNOWLEDGE#active"},
                        "ConditionExpression": "#version = :version",
                        "ExpressionAttributeNames": {"#version": "version"},
                        "ExpressionAttributeValues": {":version": knowledge_version},
                    }
                }
            )
        for key, revision in expected.items():
            condition: dict[str, Any] = (
                {"ConditionExpression": "attribute_not_exists(PK)"}
                if revision is None
                else {
                    "ConditionExpression": "#revision = :revision",
                    "ExpressionAttributeNames": {"#revision": "revision"},
                    "ExpressionAttributeValues": {":revision": revision},
                }
            )
            if key in puts:
                operations.append(
                    {
                        "Put": {
                            "TableName": self._table.name,
                            "Item": {
                                **self._key(project, key),
                                "revision": (revision or 0) + 1,
                                "body": json.dumps(
                                    puts[key], ensure_ascii=False, separators=(",", ":")
                                ),
                            },
                            **condition,
                        }
                    }
                )
            else:
                operation = "Delete" if key in (deletes or ()) else "ConditionCheck"
                operations.append(
                    {
                        operation: {
                            "TableName": self._table.name,
                            "Key": self._key(project, key),
                            **condition,
                        }
                    }
                )
        try:
            self._table.meta.client.transact_write_items(TransactItems=operations)
        except ClientError as error:
            if conflicted(error):
                raise ExpansionConflict("The reviewed registry state changed") from error
            raise
