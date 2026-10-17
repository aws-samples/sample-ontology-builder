"""An operator's collection attached to a project as one upload: its ordered source objects
already in our account composed into one object under the project's uploads/, then
prepared as any upload (json_import.begin_preparation) and imported as any file source
(file_sources). No browser takes this path; its uploads are the operator's."""

import uuid
from datetime import UTC, datetime
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from application.projects.csv_import import CsvUploadRepository
from application.projects.csv_warehouse import Upload
from core.sources.json_files import JsonLimits

# Two deliveries of one collection, composed by an operator, hold more than a browser's
# 1 GiB file: their input bound is raised here alone, every other bound kept (prepared
# output, rows, record size, tables and columns), the browser's upload unchanged.
OPERATOR_LIMITS = JsonLimits(bytes=3 * 1024**3 // 2)


class ComposeFailed(ValueError):
    """A collection not composed: a piece changed, too large in all, or not joinable."""


class SourcePiece(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bucket: str = Field(min_length=3, max_length=63)
    key: str = Field(min_length=1, max_length=1024)
    size: int = Field(ge=0)


class AttachRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # The upload's file name: its stem names the collection's table.
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,99}\.jsonl$")
    pieces: list[SourcePiece] = Field(min_length=1, max_length=1000)


class Composer(Protocol):
    def compose(self, pieces: list[SourcePiece], key: str, limit: int) -> int: ...


def attach(
    uploads: CsvUploadRepository,
    composer: Composer,
    project_id: str,
    request: AttachRequest,
    created_by: str,
    limits: JsonLimits,
) -> Upload:
    """The collection composed and recorded as an upload of the project, not yet prepared.
    Refused before any copy when its pieces' listed bytes pass the input bound (a gzip
    piece's decompressed bytes are bounded while composing)."""
    listed = sum(p.size for p in request.pieces if not p.key.endswith(".gz"))
    if listed > limits.bytes:
        raise ComposeFailed(f"{request.name}: {listed} bytes, over the {limits.bytes} limit")
    upload_id = f"upload-{uuid.uuid4().hex[:12]}"
    key = f"uploads/{project_id}/{upload_id}/{request.name}"
    size = composer.compose(request.pieces, key, limits.bytes)
    upload = Upload(
        id=upload_id,
        project_id=project_id,
        file_name=request.name,
        key=key,
        created_by=created_by,
        created_at=datetime.now(UTC),
        size=size,
        json_input_bytes=limits.bytes,
    )
    uploads.put(upload)
    return upload
