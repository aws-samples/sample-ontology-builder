"""Our own account's side of CSV sources: uploads, the data lake, Glue and Athena."""

from contextlib import AbstractContextManager
from datetime import datetime
from typing import BinaryIO, Literal, Protocol

from pydantic import BaseModel

from core.analysis.athena import QueryResult
from core.sources.catalog import Catalog

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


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
    json_status: Literal["", "queued", "preparing", "ready", "failed"] = ""
    json_token: str = ""
    json_started_at: datetime | None = None
    json_manifest_key: str = ""
    json_error: str = ""
    json_prefix: str = ""
    json_source_version: str = ""
    json_source_etag: str = ""
    json_owner: str = ""
    # Its preparation's input bound, when not JsonLimits' default (0): set by an operator's
    # attach alone (file_attach.OPERATOR_LIMITS), never by a browser's upload.
    json_input_bytes: int = 0


class ObjectVersion(BaseModel):
    etag: str
    version_id: str = ""
    size: int


class JsonWarehouse(Protocol):
    def object_version(self, key: str) -> ObjectVersion: ...
    def open_object(self, key: str, version: ObjectVersion) -> AbstractContextManager[BinaryIO]: ...
    def put_file(self, key: str, stream: BinaryIO) -> None: ...
    def delete_prefix(self, prefix: str) -> None: ...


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
    def replace_table(self, database: str, table: str, staging: str) -> str:
        """`table` made what `staging` is (its columns and files) in one catalog change, so
        a query reads the one or the other, never neither. `staging`'s entry is left, to
        drop (its files are `table`'s now). Returns where `table`'s files were."""

    def delete_prefix(self, prefix: str) -> None: ...
    def capture(self, database: str) -> Catalog: ...
    def location(self, key: str) -> str: ...
