"""DynamoDB implementation of the bounded expansion registry transaction."""

import json
import logging
import random
import threading
import time
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from adapters.persistence.source_epoch import conflicted, transaction_conflict
from application.knowledge.expansion_store import ExpansionConflict, Row, validate_transaction

RUNS_AS = {
    "DynamoExpansionRepository": ("api", "worker"),
    "DynamoExpansionReader": (
        "answerer",
        "api",
        "evaluator",
        "steward",
        "worker",
        "mcp",
        "mcp_auth",
    ),
    "moved": ("api", "worker"),
}

log = logging.getLogger(__name__)

# The project's registry revision (ExpansionRepository.revision): beside its rows, never
# one of them (no EXPANSION# page reads it).
_REVISION = "EXPANSION_REVISION"

# A write cancelled for another transaction in flight on one of its items, no condition
# failed (source_epoch.transaction_conflict), wrote nothing: it is sent again, its
# conditions read again each time, this many times at most; past them it is the conflict
# it was read as before.
TRANSACTION_TRIES = 6

# A guarded write (knowledge_version) checks the project's KNOWLEDGE#active in its own
# transaction: one item every guarded write of the project holds while it runs. DynamoDB
# cancels a transaction one of whose items another in flight holds, a ConditionCheck's item
# as any other, so it never runs two of them at once: sent at once, an analysis's receipts
# (expansion_intake.RECEIPT_WRITERS) cancelled one another, each read as the reviewed state
# changed, and the publish's expansion step failed in every round. This process sends a
# project's guarded writes one at a time, whichever repository sends them; the rest of each
# writer's work (its reads, its artifacts) is still done at once.
_GUARDED: dict[tuple[str, str], threading.Lock] = {}
_GUARDED_LOCK = threading.Lock()


def _guarded(table: str, project: str) -> threading.Lock:
    with _GUARDED_LOCK:
        return _GUARDED.setdefault((table, project), threading.Lock())


def moved(table: Any, project: str) -> None:
    """The project's registry revision moved, after a write of its rows, never before: one
    reading the new number reads what moved it. A write whose move fails (or a process gone
    between the two) leaves the number behind: a reader keeping a read by it reads again
    at its own time bound (question_runner.DEFINITIONS_KEPT_S), logged here."""
    try:
        table.update_item(
            Key={"PK": f"PROJECT#{project}", "SK": _REVISION},
            UpdateExpression="ADD revision :one",
            ExpressionAttributeValues={":one": 1},
        )
    except ClientError:
        log.exception("expansion.revision_unmoved project=%s", project)


class DynamoExpansionReader:
    def __init__(self, table_name: str, table: Any = None) -> None:
        """`table`: the table of that name its caller holds open already."""
        self._table = table or boto3.resource("dynamodb").Table(table_name)

    @staticmethod
    def _key(project: str, key: str) -> dict[str, str]:
        return {"PK": f"PROJECT#{project}", "SK": f"EXPANSION#{key}"}

    @staticmethod
    def _row(item: dict[str, Any]) -> Row:
        return Row(item["SK"][len("EXPANSION#") :], int(item["revision"]), json.loads(item["body"]))

    def get(self, project: str, key: str) -> Row | None:
        result = self._table.get_item(Key=self._key(project, key), ConsistentRead=True).get("Item")
        return self._row(result) if result else None

    def revision(self, project: str) -> int:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project}", "SK": _REVISION},
            ProjectionExpression="revision",
            ConsistentRead=True,
        ).get("Item")
        return int(item["revision"]) if item else 0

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
        if knowledge_version is None:
            self._send(project, operations)
        else:
            with _guarded(self._table.name, project):
                self._send(project, operations)
        moved(self._table, project)

    def _send(self, project: str, operations: list[dict[str, Any]]) -> None:
        for attempt in range(1, TRANSACTION_TRIES + 1):
            try:
                self._table.meta.client.transact_write_items(TransactItems=operations)
                return
            except ClientError as error:
                if transaction_conflict(error):
                    if attempt < TRANSACTION_TRIES:
                        time.sleep(random.uniform(0.05, 0.2) * attempt)
                        continue
                    log.warning(
                        "expansion.transaction_conflict project=%s attempts=%d", project, attempt
                    )
                if conflicted(error):
                    raise ExpansionConflict("The reviewed registry state changed") from error
                raise
