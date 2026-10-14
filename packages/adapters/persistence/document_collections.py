"""Additive collection records with separate readers and conditional writers."""

import builtins
from typing import Any, cast

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from adapters.persistence.source_epoch import advance, conflicted
from application.documents.collection_store import Collection, CollectionChanged, CollectionImport

RUNS_AS = {
    "DynamoCollectionReader": ("api", "worker", "mcp", "steward", "answerer"),
    "DynamoCollectionRepository": ("api", "worker"),
}


class DynamoCollectionReader:
    writable = False

    def __init__(self, table_name: str) -> None:
        self.table = boto3.resource("dynamodb").Table(table_name)

    def _body(self, project: str, id: str, prefix: str) -> str | None:
        item = self.table.get_item(
            Key={"PK": f"PROJECT#{project}", "SK": f"{prefix}#{id}"}, ConsistentRead=True
        ).get("Item")
        return str(item["body"]) if item else None

    def get(self, project: str, id: str) -> Collection | None:
        body = self._body(project, id, "DOC_COLLECTION")
        return Collection.model_validate_json(body) if body else None

    def get_import(self, project: str, id: str) -> CollectionImport | None:
        body = self._body(project, id, "DOC_IMPORT")
        return CollectionImport.model_validate_json(body) if body else None

    def put(self, value: Collection, expected: int | None) -> Collection:
        raise PermissionError("Collection reader cannot write")

    def put_import(self, value: CollectionImport, expected: int | None) -> CollectionImport:
        raise PermissionError("Collection reader cannot write")

    def list(self, project: str) -> builtins.list[Collection]:
        args: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project}")
            & Key("SK").begins_with("DOC_COLLECTION#"),
            "ConsistentRead": True,
        }
        values: builtins.list[Collection] = []
        while True:
            page = self.table.query(**args)
            values.extend(Collection.model_validate_json(item["body"]) for item in page["Items"])
            if "LastEvaluatedKey" not in page:
                return values
            args["ExclusiveStartKey"] = page["LastEvaluatedKey"]


class DynamoCollectionRepository(DynamoCollectionReader):
    writable = True

    def _put[T: Collection | CollectionImport](
        self, value: T, expected: int | None, prefix: str
    ) -> T:
        saved = value.model_copy(update={"version": (expected or 0) + 1})
        args: dict[str, Any] = {
            "Item": {
                "PK": f"PROJECT#{value.project_id}",
                "SK": f"{prefix}#{value.id}",
                "body": saved.model_dump_json(),
                "revision": saved.version,
            }
        }
        args["ConditionExpression"] = (
            "attribute_not_exists(SK)" if expected is None else "revision = :version"
        )
        if expected is not None:
            args["ExpressionAttributeValues"] = {":version": expected}
        try:
            if prefix == "DOC_COLLECTION":
                self.table.meta.client.transact_write_items(
                    TransactItems=[
                        {"Put": {"TableName": self.table.name, **args}},
                        advance(self.table.name, value.project_id),
                    ]
                )
            else:
                self.table.put_item(**args)
        except ClientError as error:
            if conflicted(error):
                raise CollectionChanged(value.id) from error
            raise
        return cast(T, saved)

    def put(self, value: Collection, expected: int | None) -> Collection:
        return self._put(value, expected, "DOC_COLLECTION")

    def put_import(self, value: CollectionImport, expected: int | None) -> CollectionImport:
        return self._put(value, expected, "DOC_IMPORT")
