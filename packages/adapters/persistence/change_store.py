"""Change sets in DynamoDB: the ChangeRepository of application.knowledge.change_store."""

import builtins
import uuid
from datetime import UTC, datetime
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

# Its CLAIM_HOLDS is read when a change is claimed: the rule is application's.
from application.knowledge import change_store as change_rules
from application.knowledge.change_store import ChangeBusy, ChangeSet, pending_key
from core.knowledge.model import STORED

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "DynamoChangeRepository": ("answerer", "api", "steward", "worker"),
    "index_pending": ("operator",),
}


class DynamoChangeRepository:
    """PK PROJECT#{project}, SK CHANGE#{id}."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def put(self, change: ChangeSet, claimed: str | None = None) -> None:
        # Its status beside the record, for a claim's condition to read; a claim is not
        # in the item written, so writing it lets the claim go.
        item: dict[str, Any] = {
            "PK": f"PROJECT#{change.project_id}",
            "SK": f"CHANGE#{change.id}",
            "change": change.model_dump_json(),
            "status": change.status,
        }
        if change.status == "pending":
            # In GSI1 while it waits, by its author (pending_by); the write that decides
            # it writes the item without them, and it leaves the index.
            item |= pending_key(change.project_id, change.author, change.id)
        request: dict[str, Any] = {"Item": item}
        if claimed is not None:
            request["ConditionExpression"] = "claimed = :claimed"
            request["ExpressionAttributeValues"] = {":claimed": claimed}
        try:
            self._table.put_item(**request)
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise ChangeBusy(change.id) from error
            raise

    def claim(self, project_id: str, change_id: str) -> str:
        token, now = uuid.uuid4().hex, datetime.now(UTC)
        try:
            self._table.update_item(
                Key={"PK": f"PROJECT#{project_id}", "SK": f"CHANGE#{change_id}"},
                UpdateExpression="SET claimed = :token, claimed_at = :now",
                # A record written by a release before the status was beside it (one
                # rolled back to writes such) is pending only if its body says so: its
                # only "status" is its own (test_change_claims pins the shape).
                ConditionExpression=(
                    "attribute_exists(SK)"
                    " AND (#status = :pending"
                    " OR (attribute_not_exists(#status) AND contains(#change, :pending_json)))"
                    " AND (attribute_not_exists(claimed) OR claimed_at < :stale)"
                ),
                ExpressionAttributeNames={"#status": "status", "#change": "change"},
                ExpressionAttributeValues={
                    ":token": token,
                    ":now": now.isoformat(),
                    ":stale": (now - change_rules.CLAIM_HOLDS).isoformat(),
                    ":pending": "pending",
                    ":pending_json": '"status":"pending"',
                },
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise ChangeBusy(change_id) from error
            raise
        return token

    def release(self, project_id: str, change_id: str, claimed: str) -> None:
        try:
            self._table.update_item(
                Key={"PK": f"PROJECT#{project_id}", "SK": f"CHANGE#{change_id}"},
                UpdateExpression="REMOVE claimed, claimed_at",
                ConditionExpression="claimed = :claimed",
                ExpressionAttributeValues={":claimed": claimed},
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def get(self, project_id: str, change_id: str) -> ChangeSet | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"CHANGE#{change_id}"}, ConsistentRead=True
        ).get("Item")
        return ChangeSet.model_validate_json(item["change"], context=STORED) if item else None

    def pending(self, project_id: str) -> builtins.list[ChangeSet]:
        return self._pending(Key("GSI1PK").eq(f"PENDING#{project_id}"))

    def pending_by(self, project_id: str, author: str) -> builtins.list[ChangeSet]:
        entry = pending_key(project_id, author, "")
        return self._pending(
            Key("GSI1PK").eq(entry["GSI1PK"]) & Key("GSI1SK").begins_with(entry["GSI1SK"])
        )

    def _pending(self, condition: Any) -> builtins.list[ChangeSet]:
        query: dict[str, Any] = {"IndexName": "GSI1", "KeyConditionExpression": condition}
        found: builtins.list[ChangeSet] = []
        while True:
            page = self._table.query(**query)
            found += [
                ChangeSet.model_validate_json(i["change"], context=STORED) for i in page["Items"]
            ]
            if "LastEvaluatedKey" not in page:
                # The index is read a moment behind: what was decided since is not pending.
                pending = [c for c in found if c.status == "pending"]
                return sorted(pending, key=lambda c: c.id, reverse=True)
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def history(
        self, project_id: str, limit: int, before: str | None = None
    ) -> tuple[builtins.list[ChangeSet], str | None]:
        # A change's id begins with the time it was made: the key's order is its age.
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("CHANGE#"),
            "ScanIndexForward": False,
            "Limit": limit,
        }
        if before is not None:
            query["ExclusiveStartKey"] = {"PK": f"PROJECT#{project_id}", "SK": f"CHANGE#{before}"}
        page = self._table.query(**query)
        found = [ChangeSet.model_validate_json(i["change"], context=STORED) for i in page["Items"]]
        more = "LastEvaluatedKey" in page and len(found) == limit
        return found, (found[-1].id if more and found else None)


def index_pending(table: Any, project_id: str, *, apply: bool) -> dict[str, int]:
    """Each pending change set of the project written before pending ones were in GSI1
    given its entry (pending_key): once, around the deploy that reads them by it, and
    again at no cost. `apply` False only counts."""
    query: dict[str, Any] = {
        "ConsistentRead": True,
        "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
        & Key("SK").begins_with("CHANGE#"),
        "ProjectionExpression": "SK, #status, #change, GSI1PK",
        "ExpressionAttributeNames": {"#status": "status", "#change": "change"},
    }
    waiting: list[ChangeSet] = []
    while True:
        page = table.query(**query)
        for item in page["Items"]:
            change = ChangeSet.model_validate_json(item["change"], context=STORED)
            if change.status == "pending" and "GSI1PK" not in item:
                waiting.append(change)
        if "LastEvaluatedKey" not in page:
            break
        query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    indexed = 0
    for change in waiting if apply else []:
        entry = pending_key(change.project_id, change.author, change.id)
        try:
            table.update_item(
                Key={"PK": f"PROJECT#{project_id}", "SK": f"CHANGE#{change.id}"},
                UpdateExpression="SET GSI1PK = :pk, GSI1SK = :sk",
                # Still pending as it was read (a decision since wrote it without).
                ConditionExpression="contains(#change, :pending_json)",
                ExpressionAttributeNames={"#change": "change"},
                ExpressionAttributeValues={
                    ":pk": entry["GSI1PK"],
                    ":sk": entry["GSI1SK"],
                    ":pending_json": '"status":"pending"',
                },
            )
            indexed += 1
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
    return {"pending": indexed if apply else len(waiting)}
