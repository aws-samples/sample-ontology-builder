"""CSV uploads' records in DynamoDB: the CsvUploadRepository of application.projects.csv_import."""

import boto3

from application.projects.csv_warehouse import Upload

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "DynamoUploadRepository": ("api", "worker"),
}


class DynamoUploadRepository:
    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def put(self, upload: Upload) -> None:
        self._table.put_item(
            Item={
                "PK": f"PROJECT#{upload.project_id}",
                "SK": f"UPLOAD#{upload.id}",
                "upload": upload.model_dump_json(),
            }
        )

    def get(self, project_id: str, upload_id: str) -> Upload | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"UPLOAD#{upload_id}"}, ConsistentRead=True
        ).get("Item")
        return Upload.model_validate_json(item["upload"]) if item else None
