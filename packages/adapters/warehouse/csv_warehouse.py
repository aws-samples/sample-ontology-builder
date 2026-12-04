"""Our own account's side of CSV sources on S3, Glue and Athena: the CsvWarehouse of
application.projects.csv_warehouse."""

import codecs
import contextlib
import dataclasses
import tempfile
from collections.abc import Iterator
from typing import BinaryIO

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from adapters.warehouse import athena_glue as glue_access
from adapters.warehouse.athena import run_query
from application.projects.csv_warehouse import CHUNK_BYTES, ObjectVersion, project_output
from core.analysis.athena import AthenaTarget, QueryResult
from core.sources.catalog import Catalog

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "AwsCsvWarehouse": ("api", "worker"),
}


class AwsCsvWarehouse:
    def __init__(self, bucket: str, target: AthenaTarget) -> None:
        self._bucket = bucket
        self._target = target
        self._session = boto3.Session()
        # Signed for the regional host, as the document store's: a bucket made lately
        # answers the global one with a redirect a browser's upload does not follow
        # (no CORS headers on it), and a signature is bound to the host it was made for.
        region = self._session.region_name
        self._s3 = self._session.client(
            "s3",
            region_name=region,
            endpoint_url=f"https://s3.{region}.amazonaws.com",
            config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
        )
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

    def object_version(self, key: str) -> ObjectVersion:
        response = self._s3.head_object(Bucket=self._bucket, Key=key)
        return ObjectVersion(
            etag=response["ETag"],
            version_id=response.get("VersionId", ""),
            size=response["ContentLength"],
        )

    @contextlib.contextmanager
    def open_object(self, key: str, version: ObjectVersion) -> Iterator[BinaryIO]:
        options = (
            {"VersionId": version.version_id} if version.version_id else {"IfMatch": version.etag}
        )
        body = self._s3.get_object(Bucket=self._bucket, Key=key, **options)["Body"]
        try:
            yield body
        finally:
            body.close()

    def put_file(self, key: str, stream: BinaryIO) -> None:
        self._s3.upload_fileobj(stream, self._bucket, key)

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

    def replace_table(self, database: str, table: str, staging: str) -> str:
        before = self._glue.get_table(DatabaseName=database, Name=table)["Table"]
        made = self._glue.get_table(DatabaseName=database, Name=staging)["Table"]
        self._glue.update_table(
            DatabaseName=database,
            TableInput={
                "Name": table,
                "TableType": made.get("TableType", "EXTERNAL_TABLE"),
                "StorageDescriptor": made["StorageDescriptor"],
                "PartitionKeys": made.get("PartitionKeys", []),
                "Parameters": made.get("Parameters", {}),
            },
        )
        return before.get("StorageDescriptor", {}).get("Location", "")

    def delete_prefix(self, prefix: str) -> None:
        """Every version and delete marker under `prefix`, gone for good (no old version is
        kept to have back): so a folder below the top level alone, never "" or a key's
        start, which would match more than one folder (or the whole lake)."""
        if not prefix.endswith("/") or prefix.strip("/").count("/") < 1:
            raise ValueError(f"not a folder below the lake's top level: {prefix!r}")
        pages = self._s3.get_paginator("list_object_versions").paginate(
            Bucket=self._bucket, Prefix=prefix
        )
        for page in pages:
            keys = [
                {"Key": o["Key"], "VersionId": o["VersionId"]}
                for o in [*page.get("Versions", []), *page.get("DeleteMarkers", [])]
            ]
            if keys:
                self._s3.delete_objects(Bucket=self._bucket, Delete={"Objects": keys})

    def capture(self, database: str) -> Catalog:
        return glue_access.capture_catalog(self._session, [database])
