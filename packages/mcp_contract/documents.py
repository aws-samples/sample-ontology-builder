"""Document discovery, bounded source search and revision-bound evidence."""

import asyncio
import base64
import hashlib
import json
import re
import time
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from mcp_contract.api import Api, bounded, project_path, segment

SCAN_SEGMENTS = 40
SCAN_BATCHES = 12
SEARCH_SECONDS = 12.0
SEGMENT_BATCH = 5
DOCUMENT_READ_CONCURRENCY = 6


def doc_path(project_id: str, document_id: str) -> str:
    return project_path(project_id) + f"/documents/{segment(document_id)}"


async def readable(api: Api, path: str) -> dict[str, Any]:
    # Inspection/history may retain an excluded page. Current answers may not.
    return await api.get(path, {"purpose": "answer"})


def revision(document: dict[str, Any]) -> str:
    fields = (
        "id",
        "sha256",
        "file_version",
        "analysis_version",
        "segments",
        "status",
        "started_at",
    )
    value = {key: document.get(key) for key in fields}
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:24]


def describe(document: dict[str, Any]) -> dict[str, Any]:
    from core.knowledge.proposal_identity import source_family

    return {
        key: document.get(key)
        for key in (
            "id",
            "name",
            "media_type",
            "status",
            "segments",
            "analysis_version",
            "uploaded_at",
            "concepts",
            "source",
            "claims_withheld",
        )
    } | {
        "summary": str(document.get("summary", ""))[:3000],
        "source_revision": revision(document),
        "publication_revision": (
            version_revision(document, document["analysis_version"])
            if document.get("analysis_version") is not None
            else None
        ),
        "failed_batches": len(document.get("failed_batches") or {}),
        "original_family": source_family(str(document.get("sha256") or "")),
    }


def uri(project_id: str, document_id: str, stamp: str, index: int) -> str:
    return (
        f"knoria://projects/{segment(project_id)}/documents/{segment(document_id)}"
        f"/revisions/{segment(stamp)}/segments/{index}"
    )


def version_revision(document: dict[str, Any], version: int) -> str:
    return hashlib.sha256(
        json.dumps(
            [
                document.get("project_id"),
                document["id"],
                document.get("file_version"),
                document.get("sha256"),
                version,
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()[:24]


def version_uri(project_id: str, document_id: str, version: int, stamp: str, index: int) -> str:
    return (
        f"knoria://projects/{segment(project_id)}/documents/{segment(document_id)}"
        f"/analyses/{version}/revisions/{segment(stamp)}/segments/{index}"
    )


def location(part: dict[str, Any]) -> dict[str, Any]:
    return {
        key: part.get(key)
        for key in ("index", "kind", "page", "title", "start_s", "end_s", "source_locations")
    }


async def listed(api: Api, project_id: str, query: str, offset: int, limit: int) -> dict[str, Any]:
    documents = (
        await api.get(
            project_path(project_id) + "/documents",
            {"purpose": "answer", "include_connections": False},
        )
    )["documents"]
    words = query.strip().casefold()
    matching = [
        doc
        for doc in sorted(documents, key=lambda d: d["id"], reverse=True)
        if not words
        or words
        in (
            str(doc.get("name", ""))
            + " "
            + str(doc.get("summary", ""))
            + " "
            + " ".join((doc.get("concepts") or {}).keys())
        ).casefold()
    ]
    return bounded(
        {
            "documents": [describe(doc) for doc in matching[offset : offset + limit]],
            "total": len(matching),
            "next_offset": offset + limit if len(matching) > offset + limit else None,
            "searched": "document names, summaries and concept names",
        }
    )


async def evidence(
    api: Api,
    project_id: str,
    document_id: str,
    index: int,
    start: int,
    characters: int,
    expected_revision: str,
    analysis_version: int | None = None,
) -> dict[str, Any]:
    path = doc_path(project_id, document_id)
    document = await readable(api, path)
    analysis = (
        await api.get(path + "/analysis", {"version": analysis_version})
        if analysis_version is not None
        else None
    )
    stamp = (
        version_revision(document, analysis_version)
        if analysis_version is not None
        else revision(document)
    )
    if expected_revision and expected_revision != stamp:
        raise ToolError(
            "The document changed since this citation. Search again for current evidence."
        )
    if analysis_version is None and document.get("status") == "processing":
        raise ToolError("This document is being reanalyzed. Read its evidence after it finishes.")
    if analysis_version is None and index >= int(document.get("segments") or 0):
        raise ToolError("This document segment does not exist.")
    selected_version = (
        analysis_version if analysis_version is not None else document.get("analysis_version")
    )
    page = await api.get(
        path + "/segments",
        {
            "start": index,
            "limit": 1,
            **({"version": selected_version} if selected_version is not None else {}),
        },
    )
    parts = page.get("segments") or []
    if not parts or parts[0]["index"] != index:
        raise ToolError("The source segment is not available.")
    part = parts[0]
    if part.get("unread"):
        raise ToolError("This scanned segment has not been read yet.")
    text = str(part.get("text", ""))
    if start > len(text):
        raise ToolError("The requested text offset is outside this segment.")
    end = min(len(text), start + characters)
    current = await readable(api, path)
    current_stamp = (
        version_revision(current, analysis_version)
        if analysis_version is not None
        else revision(current)
    )
    if current_stamp != stamp:
        raise ToolError("The document changed while it was read. Search again.")
    described = describe(document)
    if analysis is not None:
        from core.documents.texts import meaning_revision

        described.update(
            {
                "analysis_version": analysis_version,
                "analysis_revision": meaning_revision(analysis),
                "publication_revision": stamp,
                "concepts": {},
                "status": "analyzed",
                "summary": ""
                if document.get("claims_withheld")
                else analysis.get("summary", "")[:3000],
                "segments": page["total"],
                "source_revision": stamp,
                "current_document_status": document.get("status"),
                "is_current_analysis": document.get("analysis_version") == analysis_version,
            }
        )
    return bounded(
        {
            "document": described,
            "location": location(part),
            "uri": (
                version_uri(project_id, document_id, analysis_version, stamp, index)
                if analysis_version is not None
                else uri(project_id, document_id, stamp, index)
            ),
            "source_revision": stamp,
            "text": text[start:end],
            "start": start,
            "end": end,
            "offset_unit": "unicode_codepoints",
            "total_characters": len(text),
            "next_start": end if end < len(text) else None,
            "has_page_image": bool(part.get("image_key")),
            "untrusted_content": True,
        }
    )


async def semantic_search(
    api: Api,
    project_id: str,
    query: str,
    document_id: str | None,
    limit: int,
    cursor: str,
    collection_id: str | None = None,
) -> dict[str, Any]:
    result = await api.get(
        project_path(project_id) + "/documents/search/meaning",
        {
            "query": query,
            "limit": limit,
            "cursor": cursor,
            **({"document_id": document_id} if document_id else {}),
            **({"collection_id": collection_id} if collection_id else {}),
        },
    )
    document_ids = list(dict.fromkeys(hit["document_id"] for hit in result.get("matches", [])))
    reads = asyncio.Semaphore(DOCUMENT_READ_CONCURRENCY)

    async def read_document(document_id: str) -> dict[str, Any]:
        async with reads:
            return await readable(api, doc_path(project_id, document_id))

    # Each read still checks current access. Join every started read before propagating
    # a refusal, keeping the API's original error instead of an ExceptionGroup.
    metadata = await asyncio.gather(
        *(read_document(document_id) for document_id in document_ids), return_exceptions=True
    )
    documents = {}
    for document_id, document in zip(document_ids, metadata, strict=True):
        if isinstance(document, BaseException):
            raise document
        documents[document_id] = document
    for hit in result.get("matches", []):
        id = hit["document_id"]
        doc = documents[id]
        version = hit["analysis_version"]
        if doc.get("analysis_version") != version or doc.get("status") != "analyzed":
            raise ToolError("A document changed during search; restart the search.")
        stamp = version_revision(doc, version)
        hit["source_revision"] = stamp
        hit["publication_revision"] = stamp
        hit["claims_withheld"] = bool(doc.get("claims_withheld"))
        hit["source"] = doc.get("source")
        hit["original_family"] = describe(doc)["original_family"]
        hit["uri"] = version_uri(project_id, id, version, stamp, hit["evidence"]["segment"])
    return bounded({**result, "query": query, "untrusted_content": True})


async def knowledge(
    api: Api, project_id: str, document_id: str, kind: str, offset: int, limit: int
) -> dict[str, Any]:
    path = doc_path(project_id, document_id)
    doc = await readable(api, path)
    if doc.get("analysis_version") is None or doc.get("status") != "analyzed":
        raise ToolError("This document has no completed analysis to read.")
    analysis = await api.get(
        path + "/analysis", {"version": doc["analysis_version"], "purpose": "answer"}
    )
    if revision(await readable(api, path)) != revision(doc):
        raise ToolError("The document changed while its analysis was read. Try again.")
    # Its words in the project's other languages are for screens (core.documents.texts):
    # an agent reads each assertion once, in the words it was made in.
    values = [
        {k: v for k, v in item.items() if k != "i18n"} if isinstance(item, dict) else item
        for item in analysis.get(kind) or []
    ]
    return bounded(
        {
            "document": describe(doc),
            "analysis_version": analysis["version"],
            "knowledge_version": analysis.get("knowledge_version"),
            "authority": "document_assertion",
            "kind": kind,
            "items": values[offset : offset + limit],
            "total": len(values),
            "next_offset": offset + limit if len(values) > offset + limit else None,
            "source_revision": revision(doc),
            "evidence_tool": "get_document_evidence",
            "untrusted_content": True,
        }
    )


def _encoded(value: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(value, separators=(",", ":")).encode()).decode()


def _position(cursor: str, identity: str, size: int) -> tuple[int, int, bool]:
    if not cursor:
        return 0, 0, False
    try:
        found = json.loads(base64.b64decode(cursor, altchars=b"-_", validate=True))
        if (
            set(found) != {"identity", "document", "segment", "incomplete"}
            or found["identity"] != identity
            or type(found["document"]) is not int
            or type(found["segment"]) is not int
            or not 0 <= found["document"] < size
            or found["segment"] < 0
            or type(found["incomplete"]) is not bool
        ):
            raise ValueError
        return found["document"], found["segment"], found["incomplete"]
    except (ValueError, TypeError, KeyError, UnicodeDecodeError) as error:
        raise ToolError(
            "This search cursor is invalid or its sources changed. Restart the search."
        ) from error


async def search(
    api: Api,
    project_id: str,
    query: str,
    document_id: str | None,
    limit: int,
    cursor: str,
) -> dict[str, Any]:
    if not query.strip():
        raise ToolError("Use a short keyword or phrase for source-text search.")
    if document_id:
        documents = [await readable(api, doc_path(project_id, document_id))]
    else:
        documents = (
            await api.get(
                project_path(project_id) + "/documents",
                {"purpose": "answer", "include_connections": False},
            )
        )["documents"]
    documents = sorted(documents, key=lambda doc: doc["id"])
    identity = hashlib.sha256(
        json.dumps(
            [project_id, query, document_id, [(doc["id"], revision(doc)) for doc in documents]],
            ensure_ascii=False,
        ).encode()
    ).hexdigest()
    at, index, incomplete = _position(cursor, identity, len(documents))
    # Literal, case-insensitive search keeps offsets in the original Unicode text.
    pattern = re.compile(re.escape(query.strip()), re.IGNORECASE)
    hits: list[dict[str, Any]] = []
    scanned = 0
    visited = 0
    unavailable = [
        {"document_id": doc["id"], "status": doc.get("status")}
        for doc in documents
        if doc.get("status") == "processing" or not doc.get("segments")
    ]
    incomplete |= bool(unavailable)
    unread = 0
    deadline = time.monotonic() + SEARCH_SECONDS
    while at < len(documents):
        doc = documents[at]
        total = int(doc.get("segments") or 0)
        if doc.get("status") == "processing" or total == 0:
            at, index = at + 1, 0
            continue
        if index > total:
            raise ToolError("The search cursor exceeds this document's segment count.")
        if index == total:
            at, index = at + 1, 0
            continue
        if scanned >= SCAN_SEGMENTS or visited >= SCAN_BATCHES or time.monotonic() >= deadline:
            break
        path = doc_path(project_id, doc["id"])
        page = await api.get(
            path + "/segments",
            {
                "start": index,
                "limit": min(SEGMENT_BATCH, SCAN_SEGMENTS - scanned),
                **(
                    {"version": doc["analysis_version"]}
                    if doc.get("analysis_version") is not None
                    else {}
                ),
            },
        )
        parts = page.get("segments") or []
        if not parts or int(page.get("total", -1)) != total:
            raise ToolError("Document preparation changed during the search. Restart it.")
        visited += 1
        page_hits = []
        for part in parts:
            if part["index"] != index:
                raise ToolError("Knoria returned non-contiguous document segments.")
            scanned += 1
            index += 1
            if part.get("unread"):
                unread += 1
                incomplete = True
                continue
            text = str(part.get("text", ""))
            match = pattern.search(text)
            if match:
                begin, end = max(0, match.start() - 160), min(len(text), match.end() + 320)
                stamp = revision(doc)
                page_hits.append(
                    {
                        "document_id": doc["id"],
                        "analysis_version": doc.get("analysis_version"),
                        "document_name": doc["name"],
                        "claims_withheld": bool(doc.get("claims_withheld")),
                        "document_status": doc.get("status"),
                        "location": location(part),
                        "quote": text[begin:end],
                        "start": begin,
                        "end": end,
                        "match_start": match.start(),
                        "match_end": match.end(),
                        "source_revision": stamp,
                        "publication_revision": (
                            version_revision(doc, doc["analysis_version"])
                            if doc.get("analysis_version") is not None
                            else None
                        ),
                        "uri": uri(project_id, doc["id"], stamp, part["index"]),
                        "read_with": {
                            "project_id": project_id,
                            "document_id": doc["id"],
                            "segment_index": part["index"],
                            "start": begin,
                            "characters": end - begin,
                            "source_revision": stamp,
                        },
                    }
                )
            if len(hits) + len(page_hits) >= limit:
                break
        if revision(await readable(api, path)) != revision(doc):
            raise ToolError("The document changed during the search. Restart it.")
        hits.extend(page_hits)
        if index == total:
            at, index = at + 1, 0
        if len(hits) >= limit:
            break
    finished = at >= len(documents)
    return bounded(
        {
            "matches": hits,
            "search_mode": "literal_source_text",
            "query": query,
            "searched_segments": scanned,
            "source_documents": len(documents),
            "unavailable_documents": unavailable[:20],
            "unread_segments": unread,
            "complete": finished and not incomplete,
            "scan_complete": finished,
            "next_cursor": None
            if finished
            else _encoded(
                {
                    "identity": identity,
                    "document": at,
                    "segment": index,
                    "incomplete": incomplete,
                }
            ),
            "untrusted_content": True,
        }
    )
