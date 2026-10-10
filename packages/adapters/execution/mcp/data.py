"""Lossless, permission-checked UI data. A large value is a revision-pinned JSON stream.

The preview tools remain small for a model. This contract keeps the API's public JSON,
including future fields, without a second hand-maintained Question/Answer schema.
Every page rereads the scoped API; a revision is an integrity check, never a capability.
"""

import base64
import hashlib
import json
from typing import Any, Literal

from adapters.execution.mcp.api import Api, ApiError, project_path, segment

DataKind = Literal[
    "question",
    "knowledge",
    "conversations",
    "conversation",
    "question_options",
    "question_progress",
    "document",
    "document_segments",
    "document_analysis",
]
# A full-data page is deliberately larger than a model preview. It still fits Lambda's
# 6 MiB response even when MCP includes both text and structured content. Megabyte
# pages avoid dozens of complete S3 rereads just to reconstruct one stored answer.
CHUNK_BYTES = 1_000_000
MAX_DATA_TOOL_BYTES = 1_400_000


def data_path(
    project_id: str, kind: DataKind, object_id: str = "", version: int | None = None
) -> str:
    root = project_path(project_id)
    if kind == "knowledge":
        return root + (f"/knowledge/versions/{version}" if version else "/knowledge")
    if kind == "conversations":
        return root + "/conversations"
    if kind == "question_options":
        return root + "/question-options"
    if kind == "conversation":
        return root + f"/conversations/{segment(object_id)}/questions"
    if kind in ("question", "question_progress"):
        return (
            root
            + f"/questions/{segment(object_id)}"
            + ("/progress" if kind == "question_progress" else "")
        )
    suffix = {"document": "", "document_segments": "/segments", "document_analysis": "/analysis"}
    return root + f"/documents/{segment(object_id)}{suffix[kind]}"


async def read(
    api: Api,
    project_id: str,
    kind: DataKind,
    object_id: str = "",
    version: int | None = None,
    offset: int = 0,
    revision: str = "",
) -> dict[str, Any]:
    if offset and not revision:
        raise ApiError(422, "Continuation requires the revision from the first page.")
    value = await api.get(data_path(project_id, kind, object_id, version))
    encoded = json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False
    ).encode()
    digest = hashlib.sha256(encoded).hexdigest()
    if revision and revision != digest:
        raise ApiError(
            409, "The data or your access changed. Discard earlier pages and read again."
        )
    if offset < 0 or offset >= len(encoded):
        raise ApiError(422, "The byte offset is outside this result.")
    envelope: dict[str, Any] = {
        "kind": kind,
        "revision": digest,
        "total_bytes": len(encoded),
        "offset": offset,
        "next_offset": None,
    }
    if len(encoded) <= CHUNK_BYTES * 2 // 3:
        return {**envelope, "encoding": "json", "data": value}
    end = min(offset + CHUNK_BYTES, len(encoded))
    return {
        **envelope,
        "encoding": "base64-json",
        "chunk": base64.b64encode(encoded[offset:end]).decode("ascii"),
        "next_offset": end if end < len(encoded) else None,
    }
