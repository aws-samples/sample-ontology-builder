"""Version-scoped hybrid retrieval over bounded document index shards."""

import base64
import hashlib
import json
import math
import re
import struct
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from application.documents.document_store import (
    DocumentFiles,
    DocumentRepository,
    content_prefix,
    load_segment,
)
from core.documents.model import Document, DocumentAnalysis, Evidence, Segment

SHARD_SIZE = 64
SEARCH_SHARDS = 8
CHUNK_SIZE = 2000
OVERLAP = 200
MAX_CHUNKS = 10_000
FORMAT = "document-search-1"
Embedding = Callable[[str, str], list[float]]


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _prefix(project: str, document: str, version: int) -> str:
    return content_prefix(project, document, version) + "/search"


def _terms(text: str) -> set[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return set(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))


def _pack(vector: list[float], dimension: int) -> str:
    if len(vector) != dimension or not all(math.isfinite(value) for value in vector):
        raise ValueError("Invalid embedding dimensions")
    return base64.b64encode(struct.pack(f"<{dimension}f", *vector)).decode()


def _unpack(value: str, dimension: int) -> tuple[float, ...]:
    raw = base64.b64decode(value, validate=True)
    if len(raw) != dimension * 4:
        raise ValueError("Invalid stored embedding")
    vector = struct.unpack(f"<{dimension}f", raw)
    if not all(math.isfinite(value) for value in vector):
        raise ValueError("Invalid stored embedding values")
    return vector


def _cosine(left, right) -> float:
    norm = math.sqrt(sum(v * v for v in left) * sum(v * v for v in right))
    return sum(a * b for a, b in zip(left, right, strict=True)) / norm if norm else 0.0


@dataclass
class DocumentSearch:
    documents: DocumentRepository
    files: DocumentFiles
    embed: Embedding
    model: str
    dimensions: int = 1024

    def index(
        self, document: Document, analysis: DocumentAnalysis, segments: list[Segment]
    ) -> None:
        if (document.project_id, document.id) != (analysis.project_id, analysis.document_id):
            raise ValueError("Document index scope differs from the analysis")
        prefix = _prefix(document.project_id, document.id, analysis.version)
        entries = []
        for segment in segments:
            source_hash = _hash(segment.text)
            context = " · ".join(
                [
                    document.name,
                    segment.title,
                    analysis.summary[:600],
                    segment.analysis.summary[:500] if segment.analysis else "",
                ]
            )[:1400]
            for start in range(0, len(segment.text), CHUNK_SIZE - OVERLAP):
                text = segment.text[start : start + CHUNK_SIZE]
                if not text.strip():
                    continue
                if len(entries) >= MAX_CHUNKS:
                    raise ValueError("The document exceeds the semantic index bound")
                entries.append(
                    {
                        "segment": segment.index,
                        "start": start,
                        "end": start + len(text),
                        "source_sha256": source_hash,
                        "text": text,
                        "context": context,
                    }
                )

        def embedded(entry: dict[str, Any]) -> dict[str, Any]:
            vector = self.embed(entry["context"] + "\n" + entry["text"], "GENERIC_INDEX")
            return {**entry, "vector": _pack(vector, self.dimensions)}

        with ThreadPoolExecutor(max_workers=8) as pool:
            for offset in range(0, len(entries), SHARD_SIZE):
                shard = list(pool.map(embedded, entries[offset : offset + SHARD_SIZE]))
                self.files.put_json(
                    f"{prefix}/{offset // SHARD_SIZE:05d}.json",
                    json.dumps(shard, ensure_ascii=False, separators=(",", ":")),
                )
        # Published last, and visible to search only once the matching analysis is current.
        self.files.put_json(
            f"{prefix}/manifest.json",
            json.dumps(
                {
                    "format": FORMAT,
                    "project_id": document.project_id,
                    "document_id": document.id,
                    "analysis_version": analysis.version,
                    "model": self.model,
                    "dimensions": self.dimensions,
                    "shards": math.ceil(len(entries) / SHARD_SIZE),
                    "chunks": len(entries),
                }
            ),
        )

    def search(
        self,
        project: str,
        query: str,
        document_id: str | None = None,
        limit: int = 10,
        cursor: str = "",
    ) -> dict[str, Any]:
        if not query.strip() or len(query) > 2000 or not 1 <= limit <= 20:
            raise ValueError("Invalid document search")
        if document_id:
            document = self.documents.get(project, document_id)
            if document is None or document.project_id != project:
                raise LookupError("Document not found")
            documents = [document]
        else:
            documents = sorted(
                [d for d in self.documents.list(project) if d.project_id == project],
                key=lambda d: d.id,
            )
        identity = _hash(
            json.dumps(
                [
                    project,
                    query,
                    document_id,
                    self.model,
                    self.dimensions,
                    [(d.id, d.analysis_version, d.status, d.search_indexed) for d in documents],
                ],
                ensure_ascii=False,
            )
        )
        at = shard_at = 0
        if cursor:
            try:
                if len(cursor) > 2000:
                    raise ValueError
                value = json.loads(base64.urlsafe_b64decode(cursor))
                if not isinstance(value, dict):
                    raise ValueError
                if (
                    value.get("identity") != identity
                    or type(value.get("document")) is not int
                    or type(value.get("shard")) is not int
                    or not 0 <= value["document"] < len(documents)
                    or value["shard"] < 0
                ):
                    raise ValueError
                at, shard_at = value["document"], value["shard"]
            except (ValueError, TypeError, KeyError) as error:
                raise ValueError("Search sources changed or the cursor is invalid") from error
        if not any(
            d.status == "analyzed" and d.analysis_version and d.search_indexed for d in documents
        ):
            return {
                "mode": "semantic",
                "matches": [],
                "next_cursor": "",
                "incomplete": bool(documents),
                "unavailable_documents": [d.id for d in documents],
            }
        vector = self.embed(query, "TEXT_RETRIEVAL")
        if len(vector) != self.dimensions or not all(math.isfinite(value) for value in vector):
            raise ValueError("Query embedding dimensions differ")
        terms = _terms(query)
        candidates = []
        unavailable = []
        scanned = 0
        while at < len(documents) and scanned < SEARCH_SHARDS:
            document = documents[at]
            if (
                document.status != "analyzed"
                or not document.analysis_version
                or not document.search_indexed
            ):
                unavailable.append(document.id)
                at, shard_at = at + 1, 0
                continue
            prefix = _prefix(project, document.id, document.analysis_version)
            manifest = json.loads(self.files.get_json(f"{prefix}/manifest.json"))
            if any(
                manifest.get(k) != expected
                for k, expected in {
                    "format": FORMAT,
                    "project_id": project,
                    "document_id": document.id,
                    "analysis_version": document.analysis_version,
                    "model": self.model,
                    "dimensions": self.dimensions,
                }.items()
            ):
                unavailable.append(document.id)
                at, shard_at = at + 1, 0
                continue
            if (
                type(manifest.get("chunks")) is not int
                or not 0 <= manifest["chunks"] <= MAX_CHUNKS
                or type(manifest.get("shards")) is not int
                or manifest["shards"] != math.ceil(manifest["chunks"] / SHARD_SIZE)
            ):
                raise ValueError("Invalid document index manifest")
            if shard_at > manifest["shards"]:
                raise ValueError("Search cursor exceeds its document")
            while shard_at < manifest["shards"] and scanned < SEARCH_SHARDS:
                entries = json.loads(self.files.get_json(f"{prefix}/{shard_at:05d}.json"))
                if not isinstance(entries, list) or len(entries) > SHARD_SIZE:
                    raise ValueError("Invalid document index shard")
                for entry in entries:
                    semantic = _cosine(vector, _unpack(entry["vector"], self.dimensions))
                    lexical = len(terms & _terms(entry["context"] + " " + entry["text"])) / max(
                        1, len(terms)
                    )
                    candidates.append((semantic * 0.8 + lexical * 0.2, document, entry))
                scanned += 1
                shard_at += 1
            if shard_at == manifest["shards"]:
                at, shard_at = at + 1, 0
        matches = []
        seen = set()
        for score, document, entry in sorted(candidates, key=lambda value: value[0], reverse=True):
            key = (document.id, entry["segment"])
            if key in seen:
                continue
            segment = load_segment(
                self.files, project, document.id, entry["segment"], document.content_version
            )
            if _hash(segment.text) != entry["source_sha256"]:
                unavailable.append(document.id)
                continue
            start, end = entry["start"], min(entry["end"], entry["start"] + 600)
            if not 0 <= start < end <= len(segment.text):
                raise ValueError("Index evidence exceeds its source")
            generated = next(
                (span for span in segment.generated if span.start < end and start < span.end), None
            )
            evidence = Evidence(
                segment=segment.index,
                start=start,
                end=end,
                quote=segment.text[start:end],
                origin=generated.origin if generated else segment.origin,
                box=generated.box if generated else None,
            )
            matches.append(
                {
                    "document_id": document.id,
                    "name": document.name,
                    "analysis_version": document.analysis_version,
                    "score": round(score, 6),
                    "title": segment.title,
                    "evidence": evidence.model_dump(mode="json"),
                }
            )
            seen.add(key)
            if len(matches) >= limit:
                break
        next_cursor = ""
        if at < len(documents):
            next_cursor = base64.urlsafe_b64encode(
                json.dumps(
                    {
                        "identity": identity,
                        "document": at,
                        "shard": shard_at,
                    }
                ).encode()
            ).decode()
        # A result is never returned from a version that changed during the search.
        for match in matches:
            current = self.documents.get(project, match["document_id"])
            if (
                current is None
                or current.status != "analyzed"
                or current.analysis_version != match["analysis_version"]
            ):
                raise ValueError("A document changed during search; restart the search")
        return {
            "mode": "semantic",
            "matches": matches,
            "next_cursor": next_cursor,
            "incomplete": bool(next_cursor or unavailable),
            "unavailable_documents": sorted(set(unavailable)),
        }
