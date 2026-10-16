"""An import's model spend in the table: one item an import, added to by UpdateItem's
ADD (application.documents.import_spend)."""

from decimal import Decimal

import boto3

RUNS_AS = {"DynamoImportSpend": ("worker",)}


class DynamoImportSpend:
    def __init__(self, table_name: str) -> None:
        self.table = boto3.resource("dynamodb").Table(table_name)

    def _key(self, project: str, import_id: str) -> dict[str, str]:
        return {"PK": f"PROJECT#{project}", "SK": f"IMPORT_SPEND#{import_id}"}

    def add(self, project: str, import_id: str, usd: float) -> None:
        self.table.update_item(
            Key=self._key(project, import_id),
            UpdateExpression="ADD usd :usd",
            ExpressionAttributeValues={":usd": Decimal(str(round(usd, 6)))},
        )

    def get(self, project: str, import_id: str) -> float:
        item = self.table.get_item(Key=self._key(project, import_id), ConsistentRead=True).get(
            "Item"
        )
        return float(item["usd"]) if item else 0.0
