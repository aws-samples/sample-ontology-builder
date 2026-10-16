"""Web source records in the table, under their project, written with their revision
checked (application.documents.web_store)."""

import builtins
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from application.documents.web_store import WebSource, WebSourceChanged

RUNS_AS = {"DynamoWebSources": ("api", "worker")}
PREFIX = "WEB_SOURCE"


class DynamoWebSources:
    def __init__(self, table_name: str) -> None:
        self.table = boto3.resource("dynamodb").Table(table_name)

    def get(self, project: str, id: str) -> WebSource | None:
        item = self.table.get_item(
            Key={"PK": f"PROJECT#{project}", "SK": f"{PREFIX}#{id}"}, ConsistentRead=True
        ).get("Item")
        return WebSource.model_validate_json(str(item["body"])) if item else None

    def list(self, project: str) -> builtins.list[WebSource]:
        args: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project}")
            & Key("SK").begins_with(f"{PREFIX}#"),
            "ConsistentRead": True,
        }
        values: builtins.list[WebSource] = []
        while True:
            page = self.table.query(**args)
            values.extend(WebSource.model_validate_json(str(i["body"])) for i in page["Items"])
            if "LastEvaluatedKey" not in page:
                return values
            args["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def put(self, value: WebSource, expected: int | None) -> WebSource:
        saved = value.model_copy(update={"version": (expected or 0) + 1})
        args: dict[str, Any] = {
            "Item": {
                "PK": f"PROJECT#{value.project_id}",
                "SK": f"{PREFIX}#{value.id}",
                "body": saved.model_dump_json(),
                "revision": saved.version,
            },
            "ConditionExpression": (
                "attribute_not_exists(SK)" if expected is None else "revision = :version"
            ),
        }
        if expected is not None:
            args["ExpressionAttributeValues"] = {":version": expected}
        try:
            self.table.put_item(**args)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise WebSourceChanged(value.id) from error
            raise
        return saved
