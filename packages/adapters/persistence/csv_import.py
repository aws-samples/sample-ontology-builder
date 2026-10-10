"""CSV uploads' records in DynamoDB: the CsvUploadRepository of application.projects.csv_import."""

from datetime import UTC, datetime
from typing import Any

import boto3
from botocore.exceptions import ClientError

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

    def _update_json(self, upload: Upload, condition: str, values: dict[str, Any]) -> bool:
        try:
            self._table.update_item(
                Key={"PK": f"PROJECT#{upload.project_id}", "SK": f"UPLOAD#{upload.id}"},
                UpdateExpression="SET upload = :upload, json_phase = :phase, json_token = :token",
                ConditionExpression="attribute_exists(PK) AND (" + condition + ")",
                ExpressionAttributeValues={
                    **values,
                    ":upload": upload.model_dump_json(),
                    ":phase": upload.json_status,
                    ":token": upload.json_token,
                },
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
        return True

    def claim_json(self, upload: Upload) -> bool:
        return self._update_json(
            upload,
            "attribute_not_exists(json_phase) OR json_phase = :failed",
            {":failed": "failed"},
        )

    def start_json(self, project_id: str, upload_id: str, token: str) -> Upload | None:
        upload = self.get(project_id, upload_id)
        if upload is None or upload.json_token != token:
            return None
        begun = upload.model_copy(
            update={"json_status": "preparing", "json_started_at": datetime.now(UTC)}
        )
        if not self._update_json(
            begun, "json_phase = :queued AND json_token = :token", {":queued": "queued"}
        ):
            return None
        return begun

    def finish_json(self, upload: Upload) -> bool:
        return self._update_json(
            upload,
            "json_token = :token AND (json_phase = :queued OR json_phase = :preparing)",
            {":queued": "queued", ":preparing": "preparing"},
        )

    def own_json(self, upload: Upload, source_id: str) -> bool:
        owned = upload.model_copy(update={"json_owner": source_id})
        try:
            self._table.update_item(
                Key={"PK": f"PROJECT#{upload.project_id}", "SK": f"UPLOAD#{upload.id}"},
                UpdateExpression="SET upload = :upload, json_owner = :owner",
                ConditionExpression=(
                    "json_phase = :ready AND json_token = :token AND "
                    "(attribute_not_exists(json_owner) OR json_owner = :empty "
                    "OR json_owner = :owner)"
                ),
                ExpressionAttributeValues={
                    ":upload": owned.model_dump_json(),
                    ":owner": source_id,
                    ":ready": "ready",
                    ":token": upload.json_token,
                    ":empty": "",
                },
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
        return True

    def release_json(self, upload: Upload, source_id: str) -> None:
        try:
            self._table.update_item(
                Key={"PK": f"PROJECT#{upload.project_id}", "SK": f"UPLOAD#{upload.id}"},
                UpdateExpression="SET upload = :upload REMOVE json_owner",
                ConditionExpression="json_owner = :owner AND json_token = :token",
                ExpressionAttributeValues={
                    ":upload": upload.model_copy(update={"json_owner": ""}).model_dump_json(),
                    ":owner": source_id,
                    ":token": upload.json_token,
                },
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
