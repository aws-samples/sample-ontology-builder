"""Documents in DynamoDB and their files in S3: the DocumentRepository and DocumentFiles of
application.documents.document_store."""

import builtins
import contextlib
import time
from collections.abc import Iterator
from typing import IO, Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config
from botocore.exceptions import ClientError

from adapters.persistence.source_epoch import advance, conflicted
from application.analysis.analysis_store import as_json
from application.artifacts import ArtifactNotFound
from application.documents.document_store import DocumentBusy, Stored
from core.documents.model import Document

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "DynamoDocumentReader": (
        "answerer",
        "api",
        "evaluator",
        "steward",
        "worker",
        "mcp",
        "mcp_auth",
    ),
    "DynamoDocumentRepository": ("answerer", "api", "steward", "worker", "mcp"),
    "S3DocumentFiles": ("api", "evaluator", "steward", "worker", "mcp"),
    "S3CollectionFiles": ("worker",),
}


class DynamoDocumentReader:
    """Metadata for current project documents, without write or batch permissions."""

    def __init__(self, table_name: str, table: Any = None) -> None:
        """`table`: the table of that name its caller holds open already."""
        self._table = table or boto3.resource("dynamodb").Table(table_name)

    def _key(self, project_id: str, document_id: str) -> dict[str, str]:
        prefix = "COLLECTION_DOCUMENT" if document_id.startswith("bundle-document-") else "DOCUMENT"
        return {"PK": f"PROJECT#{project_id}", "SK": f"{prefix}#{document_id}"}

    def _read(self, item: dict[str, Any]) -> Document:
        document = Document.model_validate_json(item["document"])
        return document.model_copy(update={"extracted": int(item.get("extracted", 0))})

    def get(self, project_id: str, document_id: str) -> Document | None:
        item = self._table.get_item(
            Key=self._key(project_id, document_id), ConsistentRead=True
        ).get("Item")
        return self._read(item) if item and not item.get("withdrawn") else None

    def list(self, project_id: str, *, standalone: bool = False) -> builtins.list[Document]:
        found = self._listed(project_id, "DOCUMENT#")
        if not standalone:
            found.extend(self._listed(project_id, "COLLECTION_DOCUMENT#"))
        return sorted(found, key=lambda d: d.uploaded_at, reverse=True)

    def _listed(
        self, project_id: str, prefix: str, *, withdrawn: bool = False
    ) -> builtins.list[Document]:
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with(prefix),
        }
        found: builtins.list[Document] = []
        while True:
            page = self._table.query(**query)
            found += [self._read(i) for i in page["Items"] if bool(i.get("withdrawn")) == withdrawn]
            if "LastEvaluatedKey" not in page:
                return sorted(found, key=lambda d: d.uploaded_at, reverse=True)
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]


class DynamoDocumentRepository(DynamoDocumentReader):
    """PK PROJECT#{project}, SK DOCUMENT#{id}; `extracted` is a counter beside the record."""

    def _withdrawn_key(self, project_id: str, document_id: str) -> dict[str, str]:
        return {"PK": f"PROJECT#{project_id}", "SK": f"WITHDRAWN_DOCUMENT#{document_id}"}

    def publication_guard(self, project_id: str, document_id: str) -> str | None:
        item = self._table.get_item(
            Key=self._key(project_id, document_id), ConsistentRead=True
        ).get("Item")
        return item["document"] if item and not item.get("withdrawn") else None

    def _not_withdrawn(self, document: Document) -> dict[str, Any]:
        return {
            "ConditionCheck": {
                "TableName": self._table.name,
                "Key": self._withdrawn_key(document.project_id, document.id),
                "ConditionExpression": "attribute_not_exists(PK)",
            }
        }

    def put_new(self, document: Document) -> bool:
        try:
            self._table.meta.client.transact_write_items(
                TransactItems=[
                    self._not_withdrawn(document),
                    {
                        "Put": {
                            "TableName": self._table.name,
                            "Item": {
                                **self._key(document.project_id, document.id),
                                "document": document.model_dump_json(exclude={"extracted"}),
                                "status": document.status,
                                "extracted": document.extracted,
                            },
                            "ConditionExpression": "attribute_not_exists(SK)",
                        }
                    },
                ]
            )
        except ClientError as error:
            if conflicted(error):
                return False
            raise
        return True

    def put(self, document: Document) -> None:
        # The record and its status set; the counter left to add_extracted (a put read
        # before a batch was counted would take that batch back).
        try:
            self._table.meta.client.transact_write_items(
                TransactItems=[
                    self._not_withdrawn(document),
                    {
                        "Update": {
                            "TableName": self._table.name,
                            "Key": self._key(document.project_id, document.id),
                            "UpdateExpression": (
                                "SET document = :document, #status = :status,"
                                " extracted = if_not_exists(extracted, :zero)"
                            ),
                            "ConditionExpression": "attribute_not_exists(withdrawn)",
                            "ExpressionAttributeNames": {"#status": "status"},
                            "ExpressionAttributeValues": {
                                ":document": document.model_dump_json(exclude={"extracted"}),
                                ":status": document.status,
                                ":zero": 0,
                            },
                        }
                    },
                ]
            )
        except ClientError as error:
            if conflicted(error):
                raise DocumentBusy(document.id) from error
            raise

    def put_if_current(self, document: Document) -> bool:
        try:
            self._table.update_item(
                Key=self._key(document.project_id, document.id),
                UpdateExpression="SET document = :document, #status = :status",
                ConditionExpression=(
                    "attribute_exists(SK) AND attribute_not_exists(withdrawn)"
                    " AND contains(document, :started)"
                ),
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":document": document.model_dump_json(exclude={"extracted"}),
                    ":status": document.status,
                    **as_json(document, started_at=":started"),
                },
            )
            return True
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def settle_overdue(self, read: Document, settled: Document) -> bool:
        """`settled` (a document read past its deadline, failed) kept, only while the stored
        one still is as `read` was: its status, and when its analysis began (a reanalysis
        since is another). Whether it was kept."""
        try:
            self._table.update_item(
                Key=self._key(read.project_id, read.id),
                UpdateExpression="SET document = :document, #status = :status",
                ConditionExpression=(
                    "#status = :seen AND contains(document, :started)"
                    " AND attribute_not_exists(withdrawn)"
                ),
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

    def restarted(self, read: Document, document: Document) -> bool:
        return self.settle_overdue(read, document)

    def start(self, document: Document, seen: str, *, expected: Document | None = None) -> None:
        # Only while its status is as the request read it; a document written before
        # its status was beside the record is read as it is stored: its only "status" is
        # its own (test_change_claims pins the shape).
        condition = (
            "attribute_exists(SK) AND (#status = :seen OR"
            " (attribute_not_exists(#status) AND contains(document, :seen_json)))"
        )
        values: dict[str, Any] = {
            ":document": document.model_dump_json(exclude={"extracted"}),
            ":status": document.status,
            ":zero": 0,
            ":seen": seen,
            ":seen_json": f'"status":"{seen}"',
        }
        if expected is not None:
            item = self._table.get_item(
                Key=self._key(document.project_id, document.id), ConsistentRead=True
            ).get("Item")
            current = self._read(item) if item else None
            if (
                current is None
                or current.status != seen
                or (
                    current.started_at,
                    current.processing_version,
                    current.analysis_version,
                )
                != (expected.started_at, expected.processing_version, expected.analysis_version)
            ):
                raise DocumentBusy(document.id)
            # Compare the raw body actually read: old records may omit default fields.
            # A processing -> failed cycle cannot make a stale request reuse its version.
            condition = (
                "attribute_exists(SK) AND document = :observed"
                " AND (attribute_not_exists(#status) OR #status = :seen)"
            )
            values.pop(":seen_json")
            values[":observed"] = item["document"]
        try:
            self._table.update_item(
                Key=self._key(document.project_id, document.id),
                # An analysis counts its own batches, numbered from 1: the last one's go.
                UpdateExpression=(
                    "SET document = :document, #status = :status, extracted = :zero"
                    " REMOVE extracted_batches"
                ),
                ConditionExpression=f"({condition}) AND attribute_not_exists(withdrawn)",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues=values,
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise DocumentBusy(document.id) from error
            raise

    def get_many(self, project_id: str, ids: builtins.list[str]) -> builtins.list[Document]:
        ids = list(dict.fromkeys(ids))
        found: dict[str, Document] = {}
        for start in range(0, len(ids), 100):
            pending = {
                self._table.name: {
                    "Keys": [self._key(project_id, id) for id in ids[start : start + 100]],
                    "ConsistentRead": True,
                }
            }
            for attempt in range(8):
                page = self._table.meta.client.batch_get_item(RequestItems=pending)
                for item in page.get("Responses", {}).get(self._table.name, []):
                    if not item.get("withdrawn"):
                        document = self._read(item)
                        found[document.id] = document
                pending = page.get("UnprocessedKeys") or {}
                if not pending:
                    break
                time.sleep(0.01 * 2**attempt)
            if pending:
                raise TimeoutError("Document page could not be read completely")
        return [found[id] for id in ids if id in found]

    def delete(self, project_id: str, document_id: str) -> None:
        self._table.delete_item(Key=self._key(project_id, document_id))

    def withdrawn(self, project_id: str, document_id: str) -> Document | None:
        removed = self._table.get_item(
            Key=self._withdrawn_key(project_id, document_id), ConsistentRead=True
        ).get("Item")
        if removed:
            return self._read(removed)
        # Also recognize a development release's in-place marker so a retry migrates it.
        item = self._table.get_item(
            Key=self._key(project_id, document_id), ConsistentRead=True
        ).get("Item")
        return self._read(item) if item and item.get("withdrawn") else None

    def withdrawn_list(self, project_id: str) -> builtins.list[Document]:
        return [
            *self._listed(project_id, "WITHDRAWN_DOCUMENT#"),
            *self._listed(project_id, "DOCUMENT#", withdrawn=True),
            *self._listed(project_id, "COLLECTION_DOCUMENT#", withdrawn=True),
        ]

    def withdraw(self, document: Document) -> Document:
        removed = self._table.get_item(
            Key=self._withdrawn_key(document.project_id, document.id), ConsistentRead=True
        ).get("Item")
        if removed:
            return self._read(removed)
        item = self._table.get_item(
            Key=self._key(document.project_id, document.id), ConsistentRead=True
        ).get("Item")
        current = self._read(item) if item else None
        if (
            current is None
            or current.status == "processing"
            or current.model_dump(exclude={"extracted"})
            != document.model_dump(exclude={"extracted"})
        ):
            raise DocumentBusy(document.id)
        try:
            self._table.meta.client.transact_write_items(
                TransactItems=[
                    {
                        "Delete": {
                            "TableName": self._table.name,
                            "Key": self._key(document.project_id, document.id),
                            "ConditionExpression": "document = :read",
                            "ExpressionAttributeValues": {":read": item["document"]},
                        }
                    },
                    {
                        "Put": {
                            "TableName": self._table.name,
                            "Item": {
                                **self._withdrawn_key(document.project_id, document.id),
                                "document": item["document"],
                                "status": current.status,
                                "extracted": item.get("extracted", 0),
                            },
                            "ConditionExpression": "attribute_not_exists(PK)",
                        }
                    },
                    advance(self._table.name, document.project_id),
                ]
            )
        except ClientError as error:
            if conflicted(error):
                raise DocumentBusy(document.id) from error
            raise
        return current

    def add_extracted(
        self,
        project_id: str,
        document_id: str,
        count: int,
        batch: int,
        expected: Document | None = None,
    ) -> None:
        # The count and the batches counted move together, only for a batch not counted
        # yet: `extracted_batches` is beside the count, which every release reads as before.
        try:
            self._table.update_item(
                Key=self._key(project_id, document_id),
                UpdateExpression="ADD extracted :n, extracted_batches :batch",
                ConditionExpression=(
                    "attribute_exists(document) AND attribute_not_exists(withdrawn)"
                    " AND NOT contains(extracted_batches, :number)"
                )
                + (" AND contains(document, :started)" if expected is not None else ""),
                ExpressionAttributeValues={
                    ":n": count,
                    ":batch": {batch},
                    ":number": batch,
                    **(as_json(expected, started_at=":started") if expected is not None else {}),
                },
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise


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
        try:
            return self.read(key).decode()
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in {"NoSuchKey", "NotFound", "404"}:
                raise ArtifactNotFound(key) from error
            raise

    def upload_url(self, key: str, media_type: str, expires_s: int, size: int | None = None) -> str:
        # The content type is signed, and with `size` the length too: S3 refuses a PUT
        # of another length (its signature no longer matches), so a file larger than the
        # one the server admitted is never stored.
        length = {"ContentLength": size} if size is not None else {}
        url: str = self._s3.generate_presigned_url(
            "put_object",
            Params={"Bucket": self._bucket, "Key": key, "ContentType": media_type, **length},
            ExpiresIn=expires_s,
        )
        return url

    def view_url(self, key: str, expires_s: int, version: str | None = None) -> str:
        url: str = self._s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": self._bucket, "Key": key, **_version(version)},
            ExpiresIn=expires_s,
        )
        return url

    def stat(self, key: str, version: str | None = None) -> Stored | None:
        try:
            if version is not None:
                # A version read has its own IAM permission, recorded alongside read().
                # Only its response metadata is needed; never download the whole file.
                head = self._s3.get_object(Bucket=self._bucket, Key=key, VersionId=version)
                head["Body"].close()
            else:
                head = self._s3.head_object(Bucket=self._bucket, Key=key)
        except ClientError as error:
            if error.response["Error"]["Code"] in {"404", "NoSuchKey", "NoSuchVersion", "NotFound"}:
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
        body: bytes = found["Body"].read()
        return body

    def write(self, key: str, body: bytes, media_type: str) -> None:
        self._s3.put_object(Bucket=self._bucket, Key=key, Body=body, ContentType=media_type)

    def delete_prefix(self, prefix: str) -> None:
        # Every version and delete marker, as the project eraser takes them: the bucket
        # is versioned for mistakes, and a document a person deletes is gone at once.
        from adapters.persistence.project_deletion import S3Prefixes

        S3Prefixes(self._bucket, self._s3).delete_prefix(prefix + "/")


class S3CollectionFiles(S3DocumentFiles):
    """The documents bucket as a collection's preparation reads it (the worker's):
    uploaded files streamed and copied, never held whole."""

    @contextlib.contextmanager
    def open(self, key: str, version: str | None = None) -> Iterator[IO[bytes]]:
        found = self._s3.get_object(Bucket=self._bucket, Key=key, **_version(version))
        body = found["Body"]
        try:
            yield body
        finally:
            body.close()

    def copy(self, source: str, version: str | None, target: str, media_type: str) -> None:
        # One request up to 5 GB (a file is at most core.documents.bundle.MAX_FILE_BYTES):
        # the bytes stay in S3.
        self._s3.copy_object(
            Bucket=self._bucket,
            Key=target,
            CopySource={"Bucket": self._bucket, "Key": source, **_version(version)},
            ContentType=media_type,
            MetadataDirective="REPLACE",
        )


def _version(version: str | None) -> dict[str, str]:
    return {"VersionId": version} if version else {}
