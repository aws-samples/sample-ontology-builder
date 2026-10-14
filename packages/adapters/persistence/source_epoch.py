"""DynamoDB transaction members shared by source withdrawal and knowledge activation."""

from typing import Any


def epoch_key(project: str) -> dict[str, str]:
    return {"PK": f"PROJECT#{project}", "SK": "EVIDENCE_REVISION"}


def advance(table: str, project: str) -> dict[str, Any]:
    return {
        "Update": {
            "TableName": table,
            "Key": epoch_key(project),
            "UpdateExpression": "ADD revision :one",
            "ExpressionAttributeValues": {":one": 1},
        }
    }


def check(table: str, project: str, revision: int) -> dict[str, Any]:
    return {
        "ConditionCheck": {
            "TableName": table,
            "Key": epoch_key(project),
            "ConditionExpression": (
                "attribute_not_exists(PK) OR revision = :revision"
                if revision == 0
                else "revision = :revision"
            ),
            "ExpressionAttributeValues": {":revision": revision},
        }
    }


def conflicted(error: Any) -> bool:
    return error.response["Error"]["Code"] in (
        "ConditionalCheckFailedException",
        "TransactionConflictException",
    ) or any(
        r.get("Code") in ("ConditionalCheckFailed", "TransactionConflict")
        for r in error.response.get("CancellationReasons", [])
    )
