"""Sources in DynamoDB: the SourceRepository of application.projects.source_store."""

import builtins
import json
import os
import threading
from collections import OrderedDict
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from adapters.persistence.artifacts import S3ArtifactStore
from application.documents.document_store import JsonFiles
from application.projects import source_serialization
from application.projects.source_store import (
    CsvConfig,
    FileConfig,
    Source,
    SourceChanged,
    SourceExists,
)

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
# A deleted source's mark, beside the project's records until the project is erased.
REMOVED = "SOURCE_REMOVED#"

RUNS_AS = {
    "DynamoSourceRepository": ("api", "steward", "worker"),
}


class DynamoSourceRepository:
    def __init__(
        self,
        table_name: str,
        *,
        artifacts: JsonFiles | None = None,
        artifact_bucket: str = "",
        manifest_writes: bool | None = None,
    ) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)
        self._artifacts = artifacts
        self._bucket = (
            artifact_bucket
            or getattr(artifacts, "_bucket", "")
            or os.getenv("KNORIA_ARTIFACT_BUCKET", "")
        )
        self.manifest_writes = (
            os.getenv("KNORIA_SOURCE_MANIFEST_WRITES", "") == "1"
            if manifest_writes is None
            else manifest_writes
        )
        self._stores: dict[str, JsonFiles] = {}
        self._objects: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._cache_lock = threading.RLock()

    def _artifact_store(self, bucket: str) -> JsonFiles:
        if self._bucket and bucket != self._bucket:
            raise ValueError("Source table manifest uses a different artifact bucket")
        if self._artifacts is not None:
            return self._artifacts
        if not bucket:
            raise ValueError("Source table manifests require an artifact bucket")
        if bucket not in self._stores:
            self._stores[bucket] = S3ArtifactStore(bucket)
        return self._stores[bucket]

    def _read_object(self, bucket: str, key: str) -> str:
        cache = (bucket, key)
        with self._cache_lock:
            if cache in self._objects:
                self._objects.move_to_end(cache)
                return self._objects[cache]
        content = self._artifact_store(bucket).get_json(key)
        with self._cache_lock:
            self._objects[cache] = content
            while len(self._objects) > 64:
                self._objects.popitem(last=False)
        return content

    def decode(self, body: str) -> Source:
        return source_serialization.unpack(body, self._read_object)

    def _external(self, source: Source, *, new: bool = False) -> bool:
        if not isinstance(source.config, CsvConfig):
            return False
        if self.manifest_writes or source._storage_envelope:
            return True
        if new:
            return False
        previous = self._table.get_item(
            Key={"PK": f"PROJECT#{source.project_id}", "SK": f"SOURCE#{source.id}"},
            ConsistentRead=True,
        ).get("Item")
        if previous:
            value = json.loads(previous["source"])
            if source_serialization.is_external(value):
                if value["source_storage"] != source_serialization.FORMAT:
                    raise ValueError("A newer reader is required for this source storage format")
                # Rollbacks to the compatibility reader maintain external records.
                source._storage_envelope = value
                return True
        return False

    def storage_size(self, source: Source) -> int:
        if not self._external(source):
            return len(source.model_dump_json().encode())
        bucket = self._bucket or source._storage_envelope.get("tables", {}).get("bucket", "")
        return source_serialization.projected_bytes(source, bucket)

    def _encode(self, source: Source, *, new: bool = False) -> str:
        if source.storage_unavailable:
            raise ValueError("Unavailable source metadata cannot overwrite a source")
        if not self._external(source, new=new):
            return source.model_dump_json()
        bucket = self._bucket or source._storage_envelope.get("tables", {}).get("bucket", "")
        body, objects = source_serialization.pack(source, bucket)
        previous = source._storage_envelope.get("tables", {})
        reused = {previous.get("specifications"), previous.get("states")}
        store = self._artifact_store(bucket)
        for key, content in objects.items():
            if key in reused:
                # A reused object must exist and still match its content-addressed key.
                if self._read_object(bucket, key) != content:
                    raise ValueError("Source table manifest content changed")
            else:
                with self._cache_lock:
                    cached = (bucket, key) in self._objects
                if not cached:
                    store.put_json(key, content)
            with self._cache_lock:
                self._objects[(bucket, key)] = content
                while len(self._objects) > 64:
                    self._objects.popitem(last=False)
        return body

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
        item["source"] = self._encode(stored)
        try:
            self._table.put_item(Item=item, **condition)
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise SourceChanged() from error
            raise
        source.config = stored.config
        if source_serialization.is_external(json.loads(item["source"])):
            source._storage_envelope = json.loads(item["source"])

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
        item["source"] = self._encode(stored, new=True)
        try:
            self._table.put_item(Item=item, ConditionExpression="attribute_not_exists(SK)")
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise SourceExists(source.id) from error
            raise
        source.config = stored.config
        if source_serialization.is_external(json.loads(item["source"])):
            source._storage_envelope = json.loads(item["source"])

    def get(self, project_id: str, source_id: str) -> Source | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"SOURCE#{source_id}"}, ConsistentRead=True
        ).get("Item")
        source = self.decode(item["source"]) if item else None
        if source and (source.project_id, source.id) != (project_id, source_id):
            raise ValueError("Stored source belongs to another scope")
        return source

    def delete(self, project_id: str, source_id: str) -> None:
        """Its record gone, a mark of it kept in its place (removed): the project's erasure
        still drops the Glue database an upload made. Its externally stored spec
        (source_serialization) goes with its folder, the caller's to delete."""
        pk = f"PROJECT#{project_id}"
        item = self._table.get_item(
            Key={"PK": pk, "SK": f"SOURCE#{source_id}"}, ConsistentRead=True
        ).get("Item")
        if item is None:
            return
        kind = source_serialization.metadata(item["source"]).kind
        self._table.meta.client.transact_write_items(
            TransactItems=[
                {
                    "Delete": {
                        "TableName": self._table.name,
                        "Key": {"PK": pk, "SK": f"SOURCE#{source_id}"},
                    }
                },
                {
                    "Put": {
                        "TableName": self._table.name,
                        "Item": {"PK": pk, "SK": f"{REMOVED}{source_id}", "kind": kind},
                    }
                },
            ]
        )

    def removed(self, project_id: str) -> builtins.list[tuple[str, str]]:
        """The sources deleted from the project, by id and kind."""
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with(REMOVED),
        }
        found: builtins.list[tuple[str, str]] = []
        while True:
            page = self._table.query(**query)
            found += [(i["SK"].removeprefix(REMOVED), i.get("kind", "")) for i in page["Items"]]
            if "LastEvaluatedKey" not in page:
                return found
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def list(self, project_id: str) -> builtins.list[Source]:
        return self._list(project_id, metadata_only=False)

    def list_metadata(self, project_id: str) -> builtins.list[Source]:
        return self._list(project_id, metadata_only=True)

    def _list(self, project_id: str, *, metadata_only: bool) -> builtins.list[Source]:
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("SOURCE#"),
        }
        sources: builtins.list[Source] = []
        while True:
            page = self._table.query(**query)
            for item in page["Items"]:
                if metadata_only:
                    source = source_serialization.metadata(item["source"])
                else:
                    try:
                        source = self.decode(item["source"])
                    except KeyError, ValueError, ClientError:
                        source = source_serialization.metadata(item["source"])
                        source = source.model_copy(
                            update={
                                "storage_unavailable": True,
                                "status": "importing" if source.status == "importing" else "failed",
                                "last_error": (
                                    "저장된 테이블 명세를 읽지 못했습니다. "
                                    "원본 소스 기록은 보존되어 있습니다."
                                ),
                            }
                        )
                if (source.project_id, source.id) != (
                    project_id,
                    item["SK"].removeprefix("SOURCE#"),
                ):
                    raise ValueError("Stored source belongs to another scope")
                sources.append(source)
            if "LastEvaluatedKey" not in page:
                return sources
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
