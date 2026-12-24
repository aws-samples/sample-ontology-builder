"""Additive collection records with separate readers and conditional writers."""

import builtins
from collections import OrderedDict
from threading import RLock
from typing import Any, cast

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from adapters.persistence.source_epoch import advance, conflicted
from application.documents.collection_serialization import pack, unpack
from application.documents.collection_store import Collection, CollectionChanged, CollectionImport

RUNS_AS = {
    "DynamoCollectionReader": (
        "answerer",
        "api",
        "evaluator",
        "steward",
        "worker",
        "mcp",
        "mcp_auth",
    ),
    "DynamoCollectionRepository": ("api", "worker"),
}


class DynamoCollectionReader:
    writable = False

    def __init__(self, table_name: str, table: Any = None) -> None:
        """`table`: the table of that name its caller holds open already."""
        self.table = table or boto3.resource("dynamodb").Table(table_name)
        self._pages: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._page_lock = RLock()

    def _page(self, project: str, key: str) -> str:
        cache_key = (project, key)
        with self._page_lock:
            if cache_key in self._pages:
                self._pages.move_to_end(cache_key)
                return self._pages[cache_key]
        item = self.table.get_item(
            Key={"PK": f"PROJECT#{project}", "SK": "DOC_COLLECTION_PART#" + key},
            ConsistentRead=True,
        ).get("Item")
        if item is None:
            raise CollectionChanged("Collection membership page is unavailable")
        body = str(item["body"])
        with self._page_lock:
            self._pages[cache_key] = body
            self._pages.move_to_end(cache_key)
            while len(self._pages) > 128:
                self._pages.popitem(last=False)
        return body

    def _body(self, project: str, id: str, prefix: str) -> str | None:
        item = self.table.get_item(
            Key={"PK": f"PROJECT#{project}", "SK": f"{prefix}#{id}"}, ConsistentRead=True
        ).get("Item")
        return unpack(str(item["body"]), lambda key: self._page(project, key)) if item else None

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
            values.extend(
                Collection.model_validate_json(
                    unpack(str(item["body"]), lambda key: self._page(project, key))
                )
                for item in page["Items"]
            )
            if "LastEvaluatedKey" not in page:
                return values
            args["ExclusiveStartKey"] = page["LastEvaluatedKey"]


class DynamoCollectionRepository(DynamoCollectionReader):
    writable = True

    def _put[T: Collection | CollectionImport](
        self, value: T, expected: int | None, prefix: str
    ) -> T:
        saved = value.model_copy(update={"version": (expected or 0) + 1})
        body, pages = pack(saved.model_dump(mode="json"))
        # Immutable parts are complete before CAS exposes the new root. A failed CAS
        # leaves unreachable parts, reclaimed by the existing project partition purge.
        for key, content in pages.items():
            try:
                self.table.put_item(
                    Item={
                        "PK": f"PROJECT#{value.project_id}",
                        "SK": "DOC_COLLECTION_PART#" + key,
                        "body": content,
                    },
                    ConditionExpression="attribute_not_exists(SK)",
                )
            except ClientError as error:
                if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
        args: dict[str, Any] = {
            "Item": {
                "PK": f"PROJECT#{value.project_id}",
                "SK": f"{prefix}#{value.id}",
                "body": body,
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
