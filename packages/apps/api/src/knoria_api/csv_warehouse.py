"""Our own account's side of CSV sources: uploads, the data lake, Glue and Athena."""

import codecs
import contextlib
import dataclasses
import tempfile
from datetime import datetime
from typing import Protocol

import boto3
from botocore.exceptions import ClientError
from pydantic import BaseModel

from knoria_core.analysis.athena import AthenaTarget, QueryResult, run_query
from knoria_core.sources import athena_glue
from knoria_core.sources.catalog import Catalog

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "AwsCsvWarehouse": ("api", "worker"),
}


PREVIEW_BYTES = 1024 * 1024
CHUNK_BYTES = 8 * 1024 * 1024


class Upload(BaseModel):
    """A file a user was allowed to upload. Imports refer to it by id, never by S3 key."""

    id: str
    project_id: str
    file_name: str
    key: str
    created_by: str
    created_at: datetime
    # Detected by the preview; imports use these, not values sent by the browser.
    encoding: str = ""
    delimiter: str = ""
    size: int = 0


def project_output(output_root: str, project_id: str) -> str:
    """Where a project's queries write their results: a folder of its own under the
    workgroup's output, so the results go when the project does. None configured, none."""
    return f"{output_root.rstrip('/')}/{project_id}/" if output_root else ""


class CsvWarehouse(Protocol):
    def upload_url(self, key: str, expires_s: int) -> str: ...
    def size_of(self, key: str) -> int | None:
        """Bytes of an uploaded object, or None if nothing was uploaded."""

    def head_bytes(self, key: str, count: int) -> bytes: ...
    def transcode(self, source_key: str, target_key: str, encoding: str) -> None:
        """Copy a file as UTF-8 without a byte order mark."""

    def ensure_database(self, database: str, project_id: str) -> None: ...
    def query(self, sql: str, project_id: str) -> QueryResult: ...
    def drop_table(self, database: str, table: str) -> None: ...
    def delete_prefix(self, prefix: str) -> None: ...
    def capture(self, database: str) -> Catalog: ...
    def location(self, key: str) -> str: ...


class AwsCsvWarehouse:
    def __init__(self, bucket: str, target: AthenaTarget) -> None:
        self._bucket = bucket
        self._target = target
        self._session = boto3.Session()
        self._s3 = self._session.client("s3")
        self._glue = self._session.client("glue")

    def location(self, key: str) -> str:
        return f"s3://{self._bucket}/{key}"

    def upload_url(self, key: str, expires_s: int) -> str:
        return self._s3.generate_presigned_url(
            "put_object", Params={"Bucket": self._bucket, "Key": key}, ExpiresIn=expires_s
        )

    def size_of(self, key: str) -> int | None:
        try:
            return self._s3.head_object(Bucket=self._bucket, Key=key)["ContentLength"]
        except ClientError as error:
            if error.response["Error"]["Code"] in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise

    def head_bytes(self, key: str, count: int) -> bytes:
        body = self._s3.get_object(Bucket=self._bucket, Key=key, Range=f"bytes=0-{count - 1}")
        return body["Body"].read()

    def transcode(self, source_key: str, target_key: str, encoding: str) -> None:
        # Streamed through a temporary file so memory stays flat for large files.
        decoder = codecs.getincrementaldecoder(encoding)()
        body = self._s3.get_object(Bucket=self._bucket, Key=source_key)["Body"]
        with tempfile.TemporaryFile() as out:
            for chunk in body.iter_chunks(CHUNK_BYTES):
                out.write(decoder.decode(chunk).encode("utf-8"))
            out.write(decoder.decode(b"", final=True).encode("utf-8"))
            out.seek(0)
            self._s3.upload_fileobj(out, self._bucket, target_key)

    def ensure_database(self, database: str, project_id: str) -> None:
        # The project it belongs to, read when deleted projects' leftovers are listed.
        with contextlib.suppress(self._glue.exceptions.AlreadyExistsException):
            self._glue.create_database(
                DatabaseInput={
                    "Name": database,
                    "Description": "Knoria CSV source",
                    "Parameters": {"knoria_project": project_id},
                }
            )

    def query(self, sql: str, project_id: str) -> QueryResult:
        output = project_output(self._target.output_location, project_id)
        return run_query(
            self._session, dataclasses.replace(self._target, output_location=output), sql
        )

    def drop_table(self, database: str, table: str) -> None:
        with contextlib.suppress(self._glue.exceptions.EntityNotFoundException):
            self._glue.delete_table(DatabaseName=database, Name=table)

    def delete_prefix(self, prefix: str) -> None:
        pages = self._s3.get_paginator("list_objects_v2").paginate(
            Bucket=self._bucket, Prefix=prefix
        )
        for page in pages:
            keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if keys:
                self._s3.delete_objects(Bucket=self._bucket, Delete={"Objects": keys})

    def capture(self, database: str) -> Catalog:
        return athena_glue.capture_catalog(self._session, [database])
