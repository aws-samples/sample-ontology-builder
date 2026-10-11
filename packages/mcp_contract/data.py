"""Lossless, permission-checked UI data. A large value is a revision-pinned JSON stream.

It is served as MCP resources, for display or programs: the tools a model calls stay
small. This contract keeps the API's public JSON, including future fields, without a
second hand-maintained Question/Answer schema. Every page rereads the scoped API; a
revision is an integrity check, never a capability.
"""

import base64
import hashlib
import json
from typing import Any, Literal

from mcp.shared.uri_template import UriTemplate

from mcp_contract.api import Api, ApiError, project_path, segment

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
# Each kind's resource: the scoped API's own path (data_path) under knoria://. Its first
# page has no offset; a later one names next_offset and the first page's revision.
PAGE = "{?offset,revision}"
TEMPLATES: dict[DataKind, str] = {
    "question": "knoria://projects/{project_id}/questions/{question_id}" + PAGE,
    "question_progress": "knoria://projects/{project_id}/questions/{question_id}/progress" + PAGE,
    "knowledge": "knoria://projects/{project_id}/knowledge{?version,offset,revision}",
    "conversations": "knoria://projects/{project_id}/conversations" + PAGE,
    "conversation": (
        "knoria://projects/{project_id}/conversations/{conversation_id}/questions" + PAGE
    ),
    "question_options": "knoria://projects/{project_id}/question-options" + PAGE,
    "document": "knoria://projects/{project_id}/documents/{document_id}" + PAGE,
    "document_segments": "knoria://projects/{project_id}/documents/{document_id}/segments" + PAGE,
    "document_analysis": "knoria://projects/{project_id}/documents/{document_id}/analysis" + PAGE,
}
_OBJECT = {
    "question": "question_id",
    "question_progress": "question_id",
    "conversation": "conversation_id",
    "document": "document_id",
    "document_segments": "document_id",
    "document_analysis": "document_id",
}


def data_uri(
    project_id: str,
    kind: DataKind,
    object_id: str = "",
    *,
    version: int | None = None,
    offset: int = 0,
    revision: str = "",
) -> str:
    """The resource URI of a kind's page; IDs are checked as the API path checks them."""
    data_path(project_id, kind, object_id, version)
    values = {"project_id": project_id}
    if kind in _OBJECT:
        values[_OBJECT[kind]] = object_id
    if version:
        values["version"] = str(version)
    if offset:
        values["offset"] = str(offset)
    if revision:
        values["revision"] = revision
    return UriTemplate.parse(TEMPLATES[kind]).expand(values)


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
    return page(kind, encoded, offset, revision)


def page(
    kind: str, encoded: bytes, offset: int, revision: str, *, chunk_bytes: int = CHUNK_BYTES
) -> dict[str, Any]:
    """One page of a JSON value's bytes, pinned to their digest (`revision`): the whole
    value inline when it is small, else `chunk_bytes` of it from `offset`, base64. A page
    named by a revision the value no longer has is refused (409): the reader starts again.
    The API's own reads of a large value (knoria_api.knowledge, /pages) are paged so too."""
    if offset and not revision:
        raise ApiError(422, "Continuation requires the revision from the first page.")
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
    if len(encoded) <= chunk_bytes * 2 // 3:
        return {**envelope, "encoding": "json", "data": json.loads(encoded)}
    end = min(offset + chunk_bytes, len(encoded))
    return {
        **envelope,
        "encoding": "base64-json",
        "chunk": base64.b64encode(encoded[offset:end]).decode("ascii"),
        "next_offset": end if end < len(encoded) else None,
    }
