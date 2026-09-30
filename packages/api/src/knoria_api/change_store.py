"""Change sets: edits people make to the knowledge, proposed and then applied."""

import builtins
import uuid
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

import boto3
from boto3.dynamodb.conditions import Key
from pydantic import BaseModel

from knoria_core.knowledge.edit import Change
from knoria_core.knowledge.model import STORED

# Who runs each AWS call made here (packages/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "DynamoChangeRepository": ("api", "steward", "worker"),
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


class ChangeRepository(Protocol):
    def put(self, change: ChangeSet) -> None: ...
    def get(self, project_id: str, change_id: str) -> ChangeSet | None: ...
    def list(self, project_id: str) -> builtins.list[ChangeSet]:
        """Newest first."""


class InMemoryChangeRepository:
    """The DynamoDB store's stand-in for tests, held to it by test_store_contract.py:
    a stand-in that fails it is wrong, not the store."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], ChangeSet] = {}

    def put(self, change: ChangeSet) -> None:
        self._items[(change.project_id, change.id)] = change

    def get(self, project_id: str, change_id: str) -> ChangeSet | None:
        return self._items.get((project_id, change_id))

    def list(self, project_id: str) -> builtins.list[ChangeSet]:
        mine = [c for (p, _), c in self._items.items() if p == project_id]
        return sorted(mine, key=lambda c: c.created_at, reverse=True)


class DynamoChangeRepository:
    """PK PROJECT#{project}, SK CHANGE#{id}."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def put(self, change: ChangeSet) -> None:
        self._table.put_item(
            Item={
                "PK": f"PROJECT#{change.project_id}",
                "SK": f"CHANGE#{change.id}",
                "change": change.model_dump_json(),
            }
        )

    def get(self, project_id: str, change_id: str) -> ChangeSet | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"CHANGE#{change_id}"}
        ).get("Item")
        return ChangeSet.model_validate_json(item["change"], context=STORED) if item else None

    def list(self, project_id: str) -> builtins.list[ChangeSet]:
        query: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("CHANGE#"),
        }
        found: builtins.list[ChangeSet] = []
        while True:
            page = self._table.query(**query)
            found += [
                ChangeSet.model_validate_json(i["change"], context=STORED) for i in page["Items"]
            ]
            if "LastEvaluatedKey" not in page:
                return sorted(found, key=lambda c: c.created_at, reverse=True)
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
