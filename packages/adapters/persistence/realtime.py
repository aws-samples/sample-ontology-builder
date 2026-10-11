"""Ephemeral tickets and subscriptions in a dedicated TTL table.

Project subscriptions use a strongly consistent base-table query, not an eventually
consistent index: an acknowledged subscription cannot miss the first change.
"""

from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from application.realtime import Connection, Ticket

RUNS_AS = {
    "DynamoTicketIssuer": ("api", "answerer", "realtime"),
    "DynamoRegistry": ("realtime",),
}


class DynamoTicketIssuer:
    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def issue(self, digest: str, ticket: Ticket) -> None:
        self._table.put_item(
            Item={
                "PK": f"TICKET#{digest}",
                "SK": "META",
                "body": ticket.model_dump_json(),
                "expires_at": ticket.expires_at,
            },
            ConditionExpression="attribute_not_exists(PK)",
        )


class DynamoRegistry(DynamoTicketIssuer):
    @staticmethod
    def _key(id: str) -> dict[str, str]:
        return {"PK": f"CONNECTION#{id}", "SK": "META"}

    @staticmethod
    def _member(project_id: str, id: str) -> dict[str, str]:
        return {"PK": f"PROJECT#{project_id}", "SK": f"CONNECTION#{id}"}

    def consume(self, digest: str, now: int) -> Ticket | None:
        try:
            old = self._table.delete_item(
                Key={"PK": f"TICKET#{digest}", "SK": "META"},
                ConditionExpression="expires_at > :now",
                ExpressionAttributeValues={":now": now},
                ReturnValues="ALL_OLD",
            )["Attributes"]
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return None
            raise
        return Ticket.model_validate_json(old["body"])

    @staticmethod
    def _body(connection: Connection) -> dict[str, Any]:
        return {
            "body": connection.model_dump_json(),
            "expires_at": connection.expires_at,
            "revision": connection.revision,
        }

    def connect(self, connection: Connection) -> None:
        self._table.put_item(
            Item={**self._key(connection.id), **self._body(connection)},
            ConditionExpression="attribute_not_exists(PK)",
        )

    def get(self, id: str) -> Connection | None:
        item = self._table.get_item(Key=self._key(id), ConsistentRead=True).get("Item")
        return Connection.model_validate_json(item["body"]) if item else None

    def replace(self, connection: Connection, expected: int) -> bool:
        before = self.get(connection.id)
        if before is None or before.revision != expected:
            return False
        projects = {s.project_id for s in connection.subscriptions}
        writes: list[dict[str, Any]] = [
            {
                "Put": {
                    "TableName": self._table.name,
                    "Item": {**self._key(connection.id), **self._body(connection)},
                    "ConditionExpression": "revision = :expected",
                    "ExpressionAttributeValues": {":expected": expected},
                }
            },
            *(
                {
                    "Put": {
                        "TableName": self._table.name,
                        "Item": {
                            **self._member(project_id, connection.id),
                            **self._body(connection),
                        },
                    }
                }
                for project_id in sorted(projects)
            ),
            *(
                {
                    "Delete": {
                        "TableName": self._table.name,
                        "Key": self._member(project_id, connection.id),
                    }
                }
                for project_id in {s.project_id for s in before.subscriptions} - projects
            ),
        ]
        return self._write(writes)

    def _write(self, writes: list[dict[str, Any]]) -> bool:
        try:
            self._table.meta.client.transact_write_items(TransactItems=writes)
            return True
        except ClientError as error:
            if error.response["Error"]["Code"] == "TransactionCanceledException":
                reasons = error.response.get("CancellationReasons", [])
                if reasons and reasons[0].get("Code") in (
                    "ConditionalCheckFailed",
                    "TransactionConflict",
                ):
                    return False
            raise

    def remove(self, id: str) -> None:
        for _ in range(8):
            connection = self.get(id)
            if connection is None:
                return
            # The compare-and-swap also fences a subscription arriving during disconnect.
            if self._write(
                [
                    {
                        "Delete": {
                            "TableName": self._table.name,
                            "Key": self._key(id),
                            "ConditionExpression": "revision = :expected",
                            "ExpressionAttributeValues": {":expected": connection.revision},
                        }
                    },
                    *(
                        {
                            "Delete": {
                                "TableName": self._table.name,
                                "Key": self._member(s.project_id, id),
                            }
                        }
                        for s in connection.subscriptions
                    ),
                ]
            ):
                return
        raise RuntimeError("connection write contention")

    def members(self, project_id: str) -> list[Connection]:
        query: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("CONNECTION#"),
            "ConsistentRead": True,
        }
        found: list[Connection] = []
        while True:
            page = self._table.query(**query)
            found.extend(Connection.model_validate_json(i["body"]) for i in page["Items"])
            if "LastEvaluatedKey" not in page:
                return found
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
