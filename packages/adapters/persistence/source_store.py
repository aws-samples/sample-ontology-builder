"""Sources in DynamoDB: the SourceRepository of application.projects.source_store."""

import builtins
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from application.projects.source_store import FileConfig, Source, SourceChanged, SourceExists

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "DynamoSourceRepository": ("api", "steward", "worker"),
}


class DynamoSourceRepository:
    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def put(self, source: Source) -> None:
        config = source.config
        stored = source
        condition: dict[str, Any] = {"ConditionExpression": "attribute_not_exists(file_revision)"}
        item: dict[str, Any] = {
            "PK": f"PROJECT#{source.project_id}",
            "SK": f"SOURCE#{source.id}",
        }
        if isinstance(config, FileConfig):
            next_config = config.model_copy(update={"revision": config.revision + 1})
            stored = source.model_copy(update={"config": next_config})
            item["file_revision"] = next_config.revision
            if config.revision:
                condition = {
                    "ConditionExpression": "file_revision = :revision",
                    "ExpressionAttributeValues": {":revision": config.revision},
                }
        item["source"] = stored.model_dump_json()
        try:
            self._table.put_item(Item=item, **condition)
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise SourceChanged() from error
            raise
        source.config = stored.config

    def put_new(self, source: Source) -> None:
        stored = source
        item: dict[str, Any] = {
            "PK": f"PROJECT#{source.project_id}",
            "SK": f"SOURCE#{source.id}",
        }
        if isinstance(source.config, FileConfig):
            stored = source.model_copy(
                update={"config": source.config.model_copy(update={"revision": 1})}
            )
            item["file_revision"] = 1
        item["source"] = stored.model_dump_json()
        try:
            self._table.put_item(Item=item, ConditionExpression="attribute_not_exists(SK)")
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise SourceExists(source.id) from error
            raise
        source.config = stored.config

    def get(self, project_id: str, source_id: str) -> Source | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"SOURCE#{source_id}"}, ConsistentRead=True
        ).get("Item")
        return Source.model_validate_json(item["source"]) if item else None

    def list(self, project_id: str) -> builtins.list[Source]:
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("SOURCE#"),
        }
        sources: builtins.list[Source] = []
        while True:
            page = self._table.query(**query)
            sources += [Source.model_validate_json(i["source"]) for i in page["Items"]]
            if "LastEvaluatedKey" not in page:
                return sources
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
