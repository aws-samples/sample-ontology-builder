"""Questions answered and confirmed by an editor, kept with their SQL: examples a later
question alike is answered with, when the model writes its SQL. Knowledge grown by use,
not by code."""

import builtins
from datetime import datetime
from typing import Any, Protocol

import boto3
from boto3.dynamodb.conditions import Key
from pydantic import BaseModel

from knoria_core.knowledge.model import STORED

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "DynamoVerifiedRepository": ("answerer", "api", "worker"),
}


class VerifiedQuery(BaseModel):
    id: str
    project_id: str
    question: str
    sql: str
    # The tables the SQL reads (database.table): an example goes only to those who see them.
    tables: list[str]
    # The path that wrote it: ontop or direct (or queryspec).
    engine: str
    question_id: str
    confirmed_by: str
    confirmed_at: datetime
    knowledge_version: int


class VerifiedRepository(Protocol):
    def put(self, verified: VerifiedQuery) -> None: ...
    def get(self, project_id: str, verified_id: str) -> VerifiedQuery | None: ...
    def delete(self, project_id: str, verified_id: str) -> None: ...
    def list(self, project_id: str) -> builtins.list[VerifiedQuery]:
        """Newest first."""


class InMemoryVerifiedRepository:
    """The DynamoDB store's stand-in for tests, held to it by test_store_contract.py:
    a stand-in that fails it is wrong, not the store."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], VerifiedQuery] = {}

    def put(self, verified: VerifiedQuery) -> None:
        self._items[(verified.project_id, verified.id)] = verified

    def get(self, project_id: str, verified_id: str) -> VerifiedQuery | None:
        return self._items.get((project_id, verified_id))

    def delete(self, project_id: str, verified_id: str) -> None:
        self._items.pop((project_id, verified_id), None)

    def list(self, project_id: str) -> builtins.list[VerifiedQuery]:
        mine = [v for (p, _), v in self._items.items() if p == project_id]
        return sorted(mine, key=lambda v: v.confirmed_at, reverse=True)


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


def _pairs(text: str) -> set[str]:
    squeezed = "".join(text.lower().split())
    return {squeezed[i : i + 2] for i in range(len(squeezed) - 1)}


# How alike two questions must read (shared letter pairs) for one to be the other's example.
_ALIKE = 0.25


def similar(
    verified: list[VerifiedQuery], question: str, visible: set[str], most: int = 3
) -> list[dict[str, str]]:
    """The confirmed questions most like `question`, as examples, among those whose tables
    the asker sees all of."""
    asked = _pairs(question)
    scored = []
    for item in verified:
        if not set(item.tables) <= visible:
            continue
        theirs = _pairs(item.question)
        overlap = len(asked & theirs) / (len(asked | theirs) or 1)
        if overlap >= _ALIKE:
            scored.append((overlap, item))
    scored.sort(key=lambda s: -s[0])
    return [{"question": v.question, "sql": v.sql} for _, v in scored[:most]]
