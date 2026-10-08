"""Change sets: edits people make to the knowledge, proposed and then applied."""

import builtins
import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from pydantic import BaseModel

from knoria_core.knowledge.edit import Change
from knoria_core.knowledge.model import STORED

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "DynamoChangeRepository": ("answerer", "api", "steward", "worker"),
    "index_pending": ("operator",),  # knoria_ops index-pending
}


ChangeStatus = Literal["pending", "applied", "discarded"]


class ChangeSet(BaseModel):
    id: str
    project_id: str
    title: str
    changes: list[Change]
    status: ChangeStatus
    author: str
    created_at: datetime
    # The version it was written against, and the one applying it made.
    base_version: int
    applied_version: int | None = None
    decided_by: str | None = None
    decided_at: datetime | None = None
    # Where it came from when not the knowledge editor: `conversation:{id}` for a word
    # someone taught in a conversation.
    origin: str = ""


def new_change_set(
    project_id: str,
    changes: list[Change],
    *,
    title: str,
    author: str,
    base_version: int,
    origin: str = "",
) -> ChangeSet:
    """A pending change set: it changes nothing until an editor applies it."""
    now = datetime.now(UTC)
    return ChangeSet(
        id=f"change-{now:%Y%m%d%H%M%S%f}-{uuid.uuid4().hex[:6]}",
        project_id=project_id,
        title=title,
        changes=changes,
        status="pending",
        author=author,
        created_at=now,
        base_version=base_version,
        origin=origin,
    )


# A claim left by a request that died holds no longer than this: past any request that
# decides (the API's 29 s, deadlines.API_TIMEOUT_SECONDS; a test holds it at twice that
# at least), so a live decision's claim is never taken from it.
CLAIM_HOLDS = timedelta(minutes=5)


class ChangeBusy(Exception):
    """Another request is deciding the change, or has decided it."""

    code = "change.busy"


class ChangeRepository(Protocol):
    def put(self, change: ChangeSet, claimed: str | None = None) -> None:
        """Write `change`; with `claimed`, only while that claim holds, and let it go."""

    def claim(self, project_id: str, change_id: str) -> str:
        """The change held for one request to decide (apply, discard), while it is pending
        and no other holds it: the claim's token, or ChangeBusy. Taken before a decision
        acts, so two decisions at once are one and a refusal."""

    def release(self, project_id: str, change_id: str, claimed: str) -> None:
        """Let a claim go when its decision failed."""

    def get(self, project_id: str, change_id: str) -> ChangeSet | None: ...
    def history(
        self, project_id: str, limit: int, before: str | None = None
    ) -> tuple[builtins.list[ChangeSet], str | None]:
        """At most `limit` change sets, newest first, those older than `before` (a change
        id; None: from the newest); and the id to read on from (None: no more)."""

    def pending(self, project_id: str) -> builtins.list[ChangeSet]:
        """The project's change sets waiting for review, newest first: read alone, not
        found among every change the project ever had."""

    def pending_by(self, project_id: str, author: str) -> builtins.list[ChangeSet]:
        """`author`'s change sets waiting for review, newest first."""


class InMemoryChangeRepository:
    """The DynamoDB store's stand-in for tests, held to it by test_store_contract.py:
    a stand-in that fails it is wrong, not the store."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], ChangeSet] = {}
        self._claims: dict[tuple[str, str], tuple[str, datetime]] = {}
        self._lock = threading.Lock()

    def claim(self, project_id: str, change_id: str) -> str:
        key, now = (project_id, change_id), datetime.now(UTC)
        with self._lock:
            change = self._items.get(key)
            held = self._claims.get(key)
            if change is None or change.status != "pending":
                raise ChangeBusy(change_id)
            if held and now - held[1] < CLAIM_HOLDS:
                raise ChangeBusy(change_id)
            token = uuid.uuid4().hex
            self._claims[key] = (token, now)
            return token

    def release(self, project_id: str, change_id: str, claimed: str) -> None:
        with self._lock:
            if self._claims.get((project_id, change_id), ("",))[0] == claimed:
                del self._claims[(project_id, change_id)]

    def put(self, change: ChangeSet, claimed: str | None = None) -> None:
        if claimed is not None:
            with self._lock:
                key = (change.project_id, change.id)
                if self._claims.get(key, ("",))[0] != claimed:
                    raise ChangeBusy(change.id)
                del self._claims[key]
                self._items[key] = change
                return
        self._items[(change.project_id, change.id)] = change

    def get(self, project_id: str, change_id: str) -> ChangeSet | None:
        return self._items.get((project_id, change_id))

    def _newest_first(self, project_id: str) -> builtins.list[ChangeSet]:
        mine = [c for (p, _), c in self._items.items() if p == project_id]
        return sorted(mine, key=lambda c: c.id, reverse=True)

    def history(
        self, project_id: str, limit: int, before: str | None = None
    ) -> tuple[builtins.list[ChangeSet], str | None]:
        older = [c for c in self._newest_first(project_id) if before is None or c.id < before]
        page = older[:limit]
        return page, (page[-1].id if len(older) > limit else None)

    def pending(self, project_id: str) -> builtins.list[ChangeSet]:
        return [c for c in self._newest_first(project_id) if c.status == "pending"]

    def pending_by(self, project_id: str, author: str) -> builtins.list[ChangeSet]:
        return [c for c in self.pending(project_id) if c.author == author]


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
                    ":stale": (now - CLAIM_HOLDS).isoformat(),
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


def pending_key(project_id: str, author: str, change_id: str) -> dict[str, str]:
    """A pending change set's entry in GSI1, beside the USER# entries a person's projects
    are listed by (repository.py): the project's pending sets under PENDING#{project},
    a person's among them by AUTHOR#{author}#, never a USER# key."""
    return {
        "GSI1PK": f"PENDING#{project_id}",
        "GSI1SK": f"AUTHOR#{author}#CHANGE#{change_id}",
    }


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
