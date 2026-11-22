"""Projection writes distributed over real DynamoDB partition keys.

Original document/collection/knowledge/mapping rows are transaction conditions,
not a read-then-write check. Each source head has an independent fenced lease.
"""

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from typing import Any

import boto3
from boto3.dynamodb.types import TypeDeserializer
from botocore.exceptions import ClientError

from adapters.persistence.source_epoch import conflicted
from application.knowledge.project_graph_store import (
    BUCKETS,
    GraphChanged,
    Guard,
    ProjectionHead,
    Ticket,
    partition,
)

RUNS_AS = {
    "DynamoGraphReader": ("api", "worker", "mcp"),
    "DynamoGraphRepository": ("api", "worker"),
}


class DynamoGraphReader:
    def __init__(
        self, table_name: str, *, writable: bool = False, clock: Callable[[], float] = time.time
    ) -> None:
        self.table = boto3.resource("dynamodb").Table(table_name)
        self._reader = boto3.client("dynamodb")
        self.writable, self.clock = writable, clock

    def _key(self, project: str, unit: str, kind: str) -> dict[str, str]:
        return {"PK": partition(project, unit), "SK": f"{kind}#{unit}"}

    def get(self, project: str, unit: str) -> ProjectionHead | None:
        item = self.table.get_item(
            Key=self._key(project, unit, "HEAD"),
            ConsistentRead=True,
        ).get("Item")
        return self._head(item) if item else None

    @staticmethod
    def _head(item: dict[str, Any]) -> ProjectionHead:
        return ProjectionHead(
            item["unit"],
            item["input"],
            item["artifact"],
            int(item["generation"]),
            document_id=item.get("document_id", ""),
            overview=item.get("overview", ""),
            overview_ref=item.get("overview_ref", ""),
            lookup=item.get("lookup", ""),
            search_ref=item.get("search_ref", ""),
            knowledge_version=int(item["knowledge_version"])
            if item.get("knowledge_version") is not None
            else None,
            link_concepts=tuple(item["link_concepts"])
            if item.get("link_concepts") is not None
            else None,
            connections=item.get("connections", ""),
            connections_ref=item.get("connections_ref", ""),
        )

    def heads(self, project: str) -> list[ProjectionHead]:
        def read_bucket(bucket: int) -> list[ProjectionHead]:
            heads: list[ProjectionHead] = []
            decode = TypeDeserializer()
            args: dict[str, Any] = {
                "TableName": self.table.name,
                "KeyConditionExpression": "PK = :project AND begins_with(SK, :head)",
                "ExpressionAttributeValues": {
                    ":project": {"S": f"PROJECT_GRAPH#{project}#{bucket:02d}"},
                    ":head": {"S": "HEAD#"},
                },
                "ConsistentRead": True,
            }
            while True:
                page = self._reader.query(**args)
                heads.extend(
                    self._head({k: decode.deserialize(v) for k, v in item.items()})
                    for item in page["Items"]
                )
                if "LastEvaluatedKey" not in page:
                    break
                args["ExclusiveStartKey"] = page["LastEvaluatedKey"]
            return heads

        with ThreadPoolExecutor(max_workers=8) as pool:
            heads = [head for group in pool.map(read_bucket, range(BUCKETS)) for head in group]
        return sorted(heads, key=lambda head: head.unit)


class DynamoGraphRepository(DynamoGraphReader):
    def __init__(
        self, table_name: str, *, writable: bool = True, clock: Callable[[], float] = time.time
    ) -> None:
        super().__init__(table_name, writable=writable, clock=clock)

    def _guard(self, guard: Guard) -> dict[str, Any]:
        condition: dict[str, Any] = {
            "TableName": self.table.name,
            "Key": {"PK": guard.pk, "SK": guard.sk},
            "ConditionExpression": "attribute_not_exists(PK)" if guard.absent else "#f = :v",
        }
        if not guard.absent:
            condition.update(
                ExpressionAttributeNames={"#f": guard.field},
                ExpressionAttributeValues={":v": guard.value},
            )
        return {"ConditionCheck": condition}

    def _write(self, operations: list[dict[str, Any]]) -> None:
        if not self.writable:
            raise PermissionError("Projection repository is read-only")
        if len(operations) > 100:
            raise ValueError("Projection transaction exceeds its guard budget")
        try:
            self.table.meta.client.transact_write_items(TransactItems=operations)
        except ClientError as error:
            if conflicted(error):
                raise GraphChanged("Projection input or worker changed") from error
            raise

    def claim(
        self,
        project: str,
        unit: str,
        input: str,
        worker: str,
        guards: tuple[Guard, ...],
        lease_seconds: int = 120,
    ) -> Ticket:
        key = self._key(project, unit, "JOB")
        old = self.table.get_item(Key=key, ConsistentRead=True).get("Item")
        generation = int(old["generation"]) if old else 0
        now = int(self.clock())
        ticket = Ticket(project, unit, generation + 1, input, worker, now + lease_seconds, guards)
        condition: dict[str, Any] = {
            "ConditionExpression": "generation = :generation" if old else "attribute_not_exists(PK)"
        }
        if old:
            condition["ExpressionAttributeValues"] = {":generation": generation}
        self._write(
            [
                *[self._guard(g) for g in guards],
                {
                    "Put": {
                        "TableName": self.table.name,
                        "Item": {
                            **key,
                            "generation": ticket.generation,
                            "input": input,
                            "worker": worker,
                            "expires": int(ticket.expires),
                        },
                        **condition,
                    }
                },
            ]
        )
        return ticket

    def publish(self, ticket: Ticket, artifact: str, **metadata: Any) -> ProjectionHead:
        head = ProjectionHead(ticket.unit, ticket.input, artifact, ticket.generation, **metadata)
        self._write(
            [
                *[self._guard(g) for g in ticket.guards],
                {
                    "ConditionCheck": {
                        "TableName": self.table.name,
                        "Key": self._key(ticket.project, ticket.unit, "JOB"),
                        "ConditionExpression": (
                            "generation = :generation AND #input = :input AND worker = :worker"
                            " AND expires > :now"
                        ),
                        "ExpressionAttributeNames": {"#input": "input"},
                        "ExpressionAttributeValues": {
                            ":generation": ticket.generation,
                            ":input": ticket.input,
                            ":worker": ticket.worker,
                            ":now": int(self.clock()),
                        },
                    }
                },
                {
                    "Put": {
                        "TableName": self.table.name,
                        "Item": {**self._key(ticket.project, ticket.unit, "HEAD"), **asdict(head)},
                    }
                },
            ]
        )
        return head

    def cancel(self, project: str, unit: str) -> None:
        if not self.writable:
            raise PermissionError("Projection repository is read-only")
        self.table.update_item(
            Key=self._key(project, unit, "JOB"),
            UpdateExpression="SET expires = :zero ADD generation :one",
            ExpressionAttributeValues={":zero": 0, ":one": 1},
        )
