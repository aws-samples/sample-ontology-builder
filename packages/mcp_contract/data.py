"""Lossless, permission-checked UI data. A large value is a revision-pinned JSON stream.

It is served as MCP resources, for display or programs: the tools a model calls stay
small. This contract keeps the API's public JSON, including future fields, without a
second hand-maintained Question/Answer schema. Every page rereads the scoped API; a
revision is an integrity check, never a capability.
"""

import base64
import binascii
import hashlib
import json
import threading
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from mcp.shared.uri_template import UriTemplate

from mcp_contract.api import MAX_DATA_BYTES, Api, ApiError, project_path, segment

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
        # The API answers it a page at a time (api_pages), the version as a parameter.
        return root + "/knowledge/pages"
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
    path = data_path(project_id, kind, object_id, version)
    if kind == "knowledge":
        _, whole = await api_pages(api, path, {"version": version} if version else None)
    else:
        whole = encoded(await api.get(path))
    return page(kind, whole, offset, revision)


def encoded(value: Any) -> bytes:
    """A value's JSON as its pages are of it: what `revision` is the digest of."""
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False
    ).encode()


def page(
    kind: str,
    encoded: bytes,
    offset: int,
    revision: str,
    *,
    chunk_bytes: int = CHUNK_BYTES,
    inline: bool = True,
) -> dict[str, Any]:
    """One page of a JSON value's bytes, pinned to their digest (`revision`): the whole
    value inline when it is small, else `chunk_bytes` of it from `offset`, base64. A page
    named by a revision the value no longer has is refused (409): the reader starts again.
    The API's own reads of a large value (knoria_api.knowledge, /pages) are paged so too,
    of the same bytes (encoded)."""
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
    if inline and len(encoded) <= chunk_bytes * 2 // 3:
        return {**envelope, "encoding": "json", "data": json.loads(encoded)}
    end = min(offset + chunk_bytes, len(encoded))
    return {
        **envelope,
        "encoding": "base64-json",
        "chunk": base64.b64encode(encoded[offset:end]).decode("ascii"),
        "next_offset": end if end < len(encoded) else None,
    }


class Incomplete(ValueError):
    """Pages that do not join into the value their first page named."""


Fetch = Callable[[int, str], Awaitable[dict[str, Any]]]


async def joined(
    kind: str, fetch: Fetch, kept: Joined | None = None
) -> tuple[dict[str, Any], bytes]:
    """The value `fetch(offset, revision)`'s pages (page()) are of, and its bytes, checked
    against the first page's revision and size; Incomplete when they do not join. A page
    refused for a revision since changed (409) is `fetch`'s to raise. `kept`: values
    joined before, by revision: one the first page names is not read again past it."""
    offset, revision, total = 0, "", 0
    assembled = bytearray()
    while True:
        found = await fetch(offset, revision)
        try:
            if not revision:
                revision, total = found["revision"], found["total_bytes"]
                if kept is not None and (known := kept.get(revision)) is not None:
                    return known
            if (
                not isinstance(total, int)
                or not 0 < total <= MAX_DATA_BYTES
                or found["revision"] != revision
                or found["total_bytes"] != total
                or found["offset"] != offset
                or found["kind"] != kind
            ):
                raise ValueError("page identity")
            if found["encoding"] == "json":
                value = found["data"]
                whole = encoded(value)
                if offset or found["next_offset"] is not None:
                    raise ValueError("inline continuation")
            else:
                if found["encoding"] != "base64-json":
                    raise ValueError("encoding")
                chunk = base64.b64decode(found["chunk"], validate=True)
                if not chunk or len(assembled) + len(chunk) > total:
                    raise ValueError("chunk size")
                assembled.extend(chunk)
                if found["next_offset"] is not None:
                    offset = found["next_offset"]
                    if type(offset) is not int or offset != len(assembled) or offset >= total:
                        raise ValueError("continuation")
                    continue
                whole = bytes(assembled)
                value = json.loads(whole)
            if (
                len(whole) != total
                or hashlib.sha256(whole).hexdigest() != revision
                or not isinstance(value, dict)
            ):
                raise ValueError("integrity")
            if kept is not None:
                kept.put(revision, (value, whole))
            return value, whole
        except (KeyError, TypeError, ValueError, binascii.Error) as error:
            raise Incomplete(kind) from error


class Joined:
    """Values joined from their pages, by revision (the digest of their bytes), the last
    `most` of them: a reader shown the same bytes again (a revision is what it was shown,
    never a capability: the first page is read, scoped, every time) is not sent the rest.
    The values are read only."""

    def __init__(self, most: int) -> None:
        self._most = most
        self._values: OrderedDict[str, tuple[dict[str, Any], bytes]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, revision: str) -> tuple[dict[str, Any], bytes] | None:
        with self._lock:
            found = self._values.get(revision)
            if found is not None:
                self._values.move_to_end(revision)
            return found

    def put(self, revision: str, value: tuple[dict[str, Any], bytes]) -> None:
        with self._lock:
            self._values[revision] = value
            self._values.move_to_end(revision)
            while len(self._values) > self._most:
                self._values.popitem(last=False)


# The knowledge a large project's tools read (list_metrics, get_metric, describe_knowledge):
# 21 MB in 8 pages, joined and parsed on every call, took 5-12 s a call in an agent turn
# (2026-10-23 eval S review). Two: a version and its translation, read side by side.
KNOWLEDGE_JOINED = Joined(most=2)


async def api_pages(
    api: Api, path: str, params: dict[str, Any] | None = None
) -> tuple[dict[str, Any], bytes]:
    """A value the API answers a page at a time (knoria_api.knowledge /pages: through
    CloudFront a large project's knowledge is more than one response carries), joined.
    One that changed between its pages (409) is read again from the first, as
    ProjectClient reads a resource."""

    async def fetch(offset: int, revision: str) -> dict[str, Any]:
        pinned = {"offset": offset, "revision": revision} if offset else {}
        return await api.get(path, params={**(params or {}), **pinned} or None)

    for attempt in range(3):
        try:
            return await joined("knowledge", fetch, KNOWLEDGE_JOINED)
        except ApiError as error:
            if error.status != 409 or attempt == 2:
                raise
        except Incomplete as error:
            raise ApiError(502, "Knoria returned incomplete data. Read it again.") from error
    raise AssertionError("unreachable")
