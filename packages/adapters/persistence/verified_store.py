"""Verified queries in DynamoDB: the VerifiedRepository of application.questions.verified_store."""

import builtins
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from application.questions.verified_store import VerifiedQuery, stored_json, written
from core.knowledge.model import STORED

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "DynamoVerifiedRepository": ("api", "worker"),
}


class DynamoVerifiedRepository:
    """PK PROJECT#{project}, SK VERIFIED#{id}."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def create(self, verified: VerifiedQuery) -> VerifiedQuery:
        made = written(verified)
        try:
            self._table.put_item(
                Item=self._item(made), ConditionExpression="attribute_not_exists(SK)"
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            kept = self.get(verified.project_id, verified.id)
            if kept is None:  # deleted between the two: kept now
                return self.create(verified)
            return kept
        return made

    def put(self, verified: VerifiedQuery) -> None:
        self._table.put_item(Item=self._item(written(verified)))

    def replace(self, verified: VerifiedQuery) -> VerifiedQuery | None:
        # The write it was read from, beside its body: what the condition compares (a case
        # kept before writes had one has none).
        if verified.revision:
            held = {
                "ConditionExpression": "revision = :rev",
                "ExpressionAttributeValues": {":rev": verified.revision},
            }
        else:
            held = {
                "ConditionExpression": "attribute_exists(SK) AND attribute_not_exists(revision)"
            }
        made = written(verified)
        try:
            self._table.put_item(Item=self._item(made), **held)
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            return None
        return made

    @staticmethod
    def _item(verified: VerifiedQuery) -> dict[str, str]:
        return {
            "PK": f"PROJECT#{verified.project_id}",
            "SK": f"VERIFIED#{verified.id}",
            "verified": stored_json(verified),
            "revision": verified.revision,
        }

    def get(self, project_id: str, verified_id: str) -> VerifiedQuery | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"VERIFIED#{verified_id}"},
            ConsistentRead=True,
        ).get("Item")
        return VerifiedQuery.model_validate_json(item["verified"], context=STORED) if item else None

    def get_many(self, project_id: str, ids: tuple[str, ...]) -> dict[str, VerifiedQuery]:
        """Strongly read the search hits in batches. Skip keys still throttled after a retry."""
        keys = [
            {"PK": f"PROJECT#{project_id}", "SK": f"VERIFIED#{key}"} for key in dict.fromkeys(ids)
        ]
        result = {}
        for start in range(0, len(keys), 100):
            pending = {
                self._table.name: {"Keys": keys[start : start + 100], "ConsistentRead": True}
            }
            for _ in range(2):
                page = self._table.meta.client.batch_get_item(RequestItems=pending)
                for item in page.get("Responses", {}).get(self._table.name, []):
                    case = VerifiedQuery.model_validate_json(item["verified"], context=STORED)
                    result[case.id] = case
                pending = page.get("UnprocessedKeys", {})
                if not pending:
                    break
        return result

    def delete(self, project_id: str, verified_id: str) -> None:
        self._table.delete_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"VERIFIED#{verified_id}"}
        )

    def list(self, project_id: str) -> builtins.list[VerifiedQuery]:
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("VERIFIED#"),
        }
        found: builtins.list[VerifiedQuery] = []
        while True:
            page = self._table.query(**query)
            found += [
                VerifiedQuery.model_validate_json(i["verified"], context=STORED)
                for i in page["Items"]
            ]
            if "LastEvaluatedKey" not in page:
                return sorted(found, key=lambda v: v.confirmed_at, reverse=True)
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
