"""DynamoDB transaction members shared by source withdrawal and knowledge activation, and
the readings of a cancelled write the stores share (conflicted, transaction_conflict)."""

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


def transaction_conflict(error: Any) -> bool:
    """A write cancelled only for another transaction in flight on one of its items, no
    condition failed: it wrote nothing, and the same write may be sent again."""
    code = error.response.get("Error", {}).get("Code")
    if code == "TransactionConflictException":
        return True
    details = error.response.get("CancellationReasons") or []
    if not isinstance(details, list) or any(not isinstance(reason, dict) for reason in details):
        return False
    reasons = [reason.get("Code") for reason in details]
    return (
        code == "TransactionCanceledException"
        and "TransactionConflict" in reasons
        and all(reason in {"None", "TransactionConflict"} for reason in reasons)
    )
