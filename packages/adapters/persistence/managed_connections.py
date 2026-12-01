"""Managed connections in DynamoDB: the ManagedConnectionRepository of application.projects.
managed_connections. Each its own item under the project (`MANAGED_CONNECTION#<id>`), out of
the `SOURCE#` prefix every release lists as sources; the project's erasure deletes it with
the rest of the partition, after its resources are removed."""

import builtins

import boto3
from boto3.dynamodb.conditions import Key

from application.projects.managed_connections import ManagedConnection

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "DynamoManagedConnections": ("api", "provisioner"),
}
PREFIX = "MANAGED_CONNECTION#"


class DynamoManagedConnections:
    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def put(self, connection: ManagedConnection) -> None:
        self._table.put_item(
            Item={
                "PK": f"PROJECT#{connection.project_id}",
                "SK": f"{PREFIX}{connection.id}",
                "connection": connection.model_dump_json(),
            }
        )

    def get(self, project_id: str, connection_id: str) -> ManagedConnection | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"{PREFIX}{connection_id}"},
            ConsistentRead=True,
        ).get("Item")
        if not item:
            return None
        found = ManagedConnection.model_validate_json(str(item["connection"]))
        if (found.project_id, found.id) != (project_id, connection_id):
            raise ValueError("Stored connection belongs to another scope")
        return found

    def list(self, project_id: str) -> builtins.list[ManagedConnection]:
        found: builtins.list[ManagedConnection] = []
        start = None
        while True:
            page = self._table.query(
                KeyConditionExpression=Key("PK").eq(f"PROJECT#{project_id}")
                & Key("SK").begins_with(PREFIX),
                ConsistentRead=True,
                **({"ExclusiveStartKey": start} if start else {}),
            )
            found += [
                ManagedConnection.model_validate_json(str(i["connection"])) for i in page["Items"]
            ]
            start = page.get("LastEvaluatedKey")
            if not start:
                return found

    def delete(self, project_id: str, connection_id: str) -> None:
        self._table.delete_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"{PREFIX}{connection_id}"}
        )
