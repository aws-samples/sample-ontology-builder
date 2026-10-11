"""An additive notification for a result kept outside DynamoDB (translation's S3 record)."""

from uuid import uuid4

import boto3

RUNS_AS = {"DynamoNotice": ("api", "worker")}


class DynamoNotice:
    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def knowledge(self, project_id: str) -> None:
        self._table.put_item(
            Item={
                "PK": f"PROJECT#{project_id}",
                "SK": "NOTICE#knowledge",
                "revision": uuid4().hex,
            }
        )
