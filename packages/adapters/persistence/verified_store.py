"""Verified queries in DynamoDB: the VerifiedRepository of application.questions.verified_store."""

import builtins
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key

from application.questions.verified_store import VerifiedQuery
from core.knowledge.model import STORED

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "DynamoVerifiedRepository": ("answerer", "api", "worker"),
}


class DynamoVerifiedRepository:
    """PK PROJECT#{project}, SK VERIFIED#{id}."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def put(self, verified: VerifiedQuery) -> None:
        self._table.put_item(
            Item={
                "PK": f"PROJECT#{verified.project_id}",
                "SK": f"VERIFIED#{verified.id}",
                "verified": verified.model_dump_json(),
            }
        )

    def get(self, project_id: str, verified_id: str) -> VerifiedQuery | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"VERIFIED#{verified_id}"},
            ConsistentRead=True,
        ).get("Item")
        return VerifiedQuery.model_validate_json(item["verified"], context=STORED) if item else None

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
