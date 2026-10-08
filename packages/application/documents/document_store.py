"""Documents: their records, their files, the segments they are cut into, their analyses.

Everything of a document lives in the documents bucket under its prefix (not in the
knowledge's artifacts, which are never deleted), so deleting a document deletes it.
"""

import builtins
import threading
from dataclasses import dataclass
from typing import Any, Protocol

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config
from botocore.exceptions import ClientError

from application.analysis.analysis_store import as_json
from application.artifacts import ArtifactStore
from core.documents.model import Document, DocumentAnalysis, Segment

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "DynamoDocumentRepository": ("answerer", "api", "steward", "worker"),
    "S3DocumentFiles": ("api", "steward", "worker"),
}


def document_prefix(project_id: str, document_id: str) -> str:
    return f"projects/{project_id}/documents/{document_id}"


def original_key(document: Document) -> str:
    return f"{document_prefix(document.project_id, document.id)}/original/{document.name}"


def segment_key(project_id: str, document_id: str, index: int) -> str:
    return f"{document_prefix(project_id, document_id)}/segments/{index:05d}.json"


def page_key(project_id: str, document_id: str, index: int) -> str:
    return f"{document_prefix(project_id, document_id)}/pages/{index:05d}.png"


def analysis_key(project_id: str, document_id: str, version: int) -> str:
    return f"{document_prefix(project_id, document_id)}/analysis/v{version:04d}.json"


def save_segment(artifacts: ArtifactStore, project_id: str, document_id: str, s: Segment) -> None:
    artifacts.put_json(segment_key(project_id, document_id, s.index), s.model_dump_json())


def load_segment(
    artifacts: ArtifactStore, project_id: str, document_id: str, index: int
) -> Segment:
    return Segment.model_validate_json(
        artifacts.get_json(segment_key(project_id, document_id, index))
    )


def save_analysis(artifacts: ArtifactStore, analysis: DocumentAnalysis) -> None:
    key = analysis_key(analysis.project_id, analysis.document_id, analysis.version)
    artifacts.put_json(key, analysis.model_dump_json())


def load_analysis(
    artifacts: ArtifactStore, project_id: str, document_id: str, version: int
) -> DocumentAnalysis:
    return DocumentAnalysis.model_validate_json(
        artifacts.get_json(analysis_key(project_id, document_id, version))
    )


def outline_key(project_id: str, document_id: str) -> str:
    return f"{document_prefix(project_id, document_id)}/outline.json"


class DocumentRepository(Protocol):
    def put(self, document: Document) -> None:
        """Write `document`; its extracted count stays the counter's (add_extracted)."""

    def start(self, document: Document, seen: str) -> None:
        """Write `document` as its analysis starts, its count from zero, only while its
        status is still `seen` (as the request read it); DocumentBusy otherwise."""

    def get(self, project_id: str, document_id: str) -> Document | None: ...
    def list(self, project_id: str) -> builtins.list[Document]:
        """Newest first."""

    def delete(self, project_id: str, document_id: str) -> None: ...
    def add_extracted(self, project_id: str, document_id: str, count: int, batch: int) -> None:
        """Count the segments of `batch`, whose extraction finished, once: parallel
        workers add at once, and a batch the state machine asks again is not more."""


class DocumentBusy(Exception):
    """The document changed since it was read: another request started it."""

    code = "document.busy"


class InMemoryDocumentRepository:
    """The DynamoDB store's stand-in for tests, held to it by test_store_contract.py:
    a stand-in that fails it is wrong, not the store."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], Document] = {}
        self._batches: dict[tuple[str, str], set[int]] = {}
        self._lock = threading.Lock()

    def put(self, document: Document) -> None:
        with self._lock:
            key = (document.project_id, document.id)
            kept = self._items.get(key)
            counted = kept.extracted if kept else document.extracted
            self._items[key] = document.model_copy(update={"extracted": counted})

    def settle_overdue(self, read: Document, settled: Document) -> bool:
        with self._lock:
            key = (read.project_id, read.id)
            now = self._items.get(key)
            if now is None or (now.status, now.started_at) != (read.status, read.started_at):
                return False
            self._items[key] = settled.model_copy(update={"extracted": now.extracted})
            return True

    def start(self, document: Document, seen: str) -> None:
        with self._lock:
            key = (document.project_id, document.id)
            kept = self._items.get(key)
            if kept is None or kept.status != seen:
                raise DocumentBusy(document.id)
            self._items[key] = document.model_copy(update={"extracted": 0})
            self._batches.pop(key, None)  # an analysis counts its own batches, from 1

    def get(self, project_id: str, document_id: str) -> Document | None:
        return self._items.get((project_id, document_id))

    def list(self, project_id: str) -> builtins.list[Document]:
        mine = [d for (p, _), d in self._items.items() if p == project_id]
        return sorted(mine, key=lambda d: d.uploaded_at, reverse=True)

    def delete(self, project_id: str, document_id: str) -> None:
        self._items.pop((project_id, document_id), None)

    def add_extracted(self, project_id: str, document_id: str, count: int, batch: int) -> None:
        with self._lock:
            key = (project_id, document_id)
            done = self._batches.setdefault(key, set())
            if batch in done:
                return
            done.add(batch)
            document = self._items[key]
            self._items[key] = document.model_copy(update={"extracted": document.extracted + count})


class DynamoDocumentRepository:
    """PK PROJECT#{project}, SK DOCUMENT#{id}; `extracted` is a counter beside the record."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def _key(self, project_id: str, document_id: str) -> dict[str, str]:
        return {"PK": f"PROJECT#{project_id}", "SK": f"DOCUMENT#{document_id}"}

    def put(self, document: Document) -> None:
        # The record and its status set; the counter left to add_extracted (a put read
        # before a batch was counted would take that batch back).
        self._table.update_item(
            Key=self._key(document.project_id, document.id),
            UpdateExpression=(
                "SET document = :document, #status = :status,"
                " extracted = if_not_exists(extracted, :zero)"
            ),
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":document": document.model_dump_json(exclude={"extracted"}),
                ":status": document.status,
                ":zero": 0,
            },
        )

    def settle_overdue(self, read: Document, settled: Document) -> bool:
        """`settled` (a document read past its deadline, failed) kept, only while the stored
        one still is as `read` was: its status, and when its analysis began (a reanalysis
        since is another). Whether it was kept."""
        try:
            self._table.update_item(
                Key=self._key(read.project_id, read.id),
                UpdateExpression="SET document = :document, #status = :status",
                ConditionExpression="#status = :seen AND contains(document, :started)",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":document": settled.model_dump_json(exclude={"extracted"}),
                    ":status": settled.status,
                    ":seen": read.status,
                    **as_json(read, started_at=":started"),
                },
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
        return True

    def start(self, document: Document, seen: str) -> None:
        # Only while its status is as the request read it; a document written before
        # its status was beside the record is read as it is stored: its only "status" is
        # its own (test_change_claims pins the shape).
        try:
            self._table.update_item(
                Key=self._key(document.project_id, document.id),
                # An analysis counts its own batches, numbered from 1: the last one's go.
                UpdateExpression=(
                    "SET document = :document, #status = :status, extracted = :zero"
                    " REMOVE extracted_batches"
                ),
                ConditionExpression=(
                    "attribute_exists(SK) AND (#status = :seen OR"
                    " (attribute_not_exists(#status) AND contains(document, :seen_json)))"
                ),
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":document": document.model_dump_json(exclude={"extracted"}),
                    ":status": document.status,
                    ":zero": 0,
                    ":seen": seen,
                    ":seen_json": f'"status":"{seen}"',
                },
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise DocumentBusy(document.id) from error
            raise

    def _read(self, item: dict[str, Any]) -> Document:
        document = Document.model_validate_json(item["document"])
        return document.model_copy(update={"extracted": int(item.get("extracted", 0))})

    def get(self, project_id: str, document_id: str) -> Document | None:
        item = self._table.get_item(
            Key=self._key(project_id, document_id), ConsistentRead=True
        ).get("Item")
        return self._read(item) if item else None

    def list(self, project_id: str) -> builtins.list[Document]:
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("DOCUMENT#"),
        }
        found: builtins.list[Document] = []
        while True:
            page = self._table.query(**query)
            found += [self._read(i) for i in page["Items"]]
            if "LastEvaluatedKey" not in page:
                return sorted(found, key=lambda d: d.uploaded_at, reverse=True)
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def delete(self, project_id: str, document_id: str) -> None:
        self._table.delete_item(Key=self._key(project_id, document_id))

    def add_extracted(self, project_id: str, document_id: str, count: int, batch: int) -> None:
        # The count and the batches counted move together, only for a batch not counted
        # yet: `extracted_batches` is beside the count, which every release reads as before.
        try:
            self._table.update_item(
                Key=self._key(project_id, document_id),
                UpdateExpression="ADD extracted :n, extracted_batches :batch",
                ConditionExpression="NOT contains(extracted_batches, :number)",
                ExpressionAttributeValues={":n": count, ":batch": {batch}, ":number": batch},
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise


@dataclass(frozen=True)
class Stored:
    """A file as the bucket holds it now: its size, and its version (None: a bucket that
    keeps none), what a read or a link names to be of this file and no later one."""

    size: int
    version: str | None = None


class DocumentFiles(Protocol):
    """A document's files: the original, page images, segments and analyses as JSON,
    and links a browser can use."""

    def put_json(self, key: str, body: str) -> None: ...
    def get_json(self, key: str) -> str: ...

    def upload_url(self, key: str, media_type: str, expires_s: int) -> str: ...
    def view_url(self, key: str, expires_s: int, version: str | None = None) -> str: ...
    def stat(self, key: str) -> Stored | None: ...
    def read(self, key: str, version: str | None = None) -> bytes: ...
    def write(self, key: str, body: bytes, media_type: str) -> None: ...
    def delete_prefix(self, prefix: str) -> None: ...


class InMemoryDocumentFiles:
    """Versioned as the bucket is: each write a version (v1, v2, ...) of its key."""

    def __init__(self) -> None:
        self.items: dict[str, list[bytes]] = {}

    def put_json(self, key: str, body: str) -> None:
        self.write(key, body.encode(), "application/json")

    def get_json(self, key: str) -> str:
        return self.read(key).decode()

    def upload_url(self, key: str, media_type: str, expires_s: int) -> str:
        return f"memory://upload/{key}"

    def view_url(self, key: str, expires_s: int, version: str | None = None) -> str:
        return f"memory://view/{key}" + (f"?version={version}" if version else "")

    def stat(self, key: str) -> Stored | None:
        kept = self.items.get(key)
        return Stored(len(kept[-1]), f"v{len(kept)}") if kept else None

    def read(self, key: str, version: str | None = None) -> bytes:
        kept = self.items[key]
        return kept[int(version.removeprefix("v")) - 1] if version else kept[-1]

    def write(self, key: str, body: bytes, media_type: str) -> None:
        self.items.setdefault(key, []).append(body)

    def delete_prefix(self, prefix: str) -> None:
        for key in [k for k in self.items if k.startswith(prefix)]:
            del self.items[key]


class S3DocumentFiles:
    def __init__(self, bucket: str) -> None:
        self._bucket = bucket
        # Signed for the regional host: a new bucket answers the global one with a
        # redirect, and a signature is bound to the host it was made for.
        region = boto3.session.Session().region_name
        self._s3 = boto3.client(
            "s3",
            region_name=region,
            endpoint_url=f"https://s3.{region}.amazonaws.com",
            config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
        )

    def put_json(self, key: str, body: str) -> None:
        self.write(key, body.encode(), "application/json")

    def get_json(self, key: str) -> str:
        return self.read(key).decode()

    def upload_url(self, key: str, media_type: str, expires_s: int) -> str:
        return self._s3.generate_presigned_url(
            "put_object",
            Params={"Bucket": self._bucket, "Key": key, "ContentType": media_type},
            ExpiresIn=expires_s,
        )

    def view_url(self, key: str, expires_s: int, version: str | None = None) -> str:
        return self._s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": self._bucket, "Key": key, **_version(version)},
            ExpiresIn=expires_s,
        )

    def stat(self, key: str) -> Stored | None:
        try:
            head = self._s3.head_object(Bucket=self._bucket, Key=key)
        except ClientError as error:
            if error.response["Error"]["Code"] in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise
        # "null": an object put before the bucket kept versions, read as the key alone.
        version = head.get("VersionId")
        return Stored(head["ContentLength"], version if version not in {None, "null"} else None)

    def read(self, key: str, version: str | None = None) -> bytes:
        if version:
            # A version read is a permission of its own (s3:GetObjectVersion, aws-calls.txt).
            found = self._s3.get_object(Bucket=self._bucket, Key=key, VersionId=version)
        else:
            found = self._s3.get_object(Bucket=self._bucket, Key=key)
        return found["Body"].read()

    def write(self, key: str, body: bytes, media_type: str) -> None:
        self._s3.put_object(Bucket=self._bucket, Key=key, Body=body, ContentType=media_type)

    def delete_prefix(self, prefix: str) -> None:
        # Every version and delete marker, as the project eraser takes them: the bucket
        # is versioned for mistakes, and a document a person deletes is gone at once.
        from application.projects.project_deletion import S3Prefixes

        S3Prefixes(self._bucket, self._s3).delete_prefix(prefix + "/")


def _version(version: str | None) -> dict[str, str]:
    return {"VersionId": version} if version else {}
