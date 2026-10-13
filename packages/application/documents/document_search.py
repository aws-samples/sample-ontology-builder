"""Version-scoped hybrid retrieval over a document vector index (S3 Vectors).

Each document's analysis version is cut into chunks, embedded with its context, and put in
one index as `{project_id}#{document_id}#{analysis_version}#{chunk}`, its project, document
and version filterable, its place in the source (segment, start, end, the segment's hash)
beside them.
A search asks the index, filtered to the project and to each allowed document at its
current analysis version, for the nearest chunks, then reads their segments to score the
literal overlap and to check every citation against the source as it is now.

Before the vectors are put, the version's ledger (`…/search/vectors.json`) says how many
there are: what deleting a document, a project, or the versions a newer one replaced
removes, a run that stopped half way included. A document is searched only once its
record says its vectors are in this index (`search_index`): one indexed by an earlier
release, or by a release rolled back to, is said unavailable until it is loaded again
(knoria_ops vectors-backfill), never searched as if it were empty.

The shard files the release before searched (`…/search/00000.json` and its manifest) are
still written beside the vectors for one release, so rolling back to it still searches what
this one indexed. The release after stops writing them (docs/RUNBOOK.md, "문서 의미 검색
S3 Vectors"): nothing here reads them but the backfill.
"""

import base64
import hashlib
import json
import logging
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
from application.documents.document_vectors import (
    MAX_FILTER_CONSTRAINTS,
    MAX_TOP_K,
    StoredVector,
    VectorHit,
    VectorIndex,
)
from core.documents.model import Document, DocumentAnalysis, Evidence, Segment

log = logging.getLogger(__name__)

SHARD_SIZE = 64
CHUNK_SIZE = 2000
OVERLAP = 200
MAX_CHUNKS = 10_000
# The shards' format (the release before reads them; written for one release more).
FORMAT = "document-search-1"
# What Document.search_index says once the version's vectors are in the index. The index
# is of one model and dimension (data-stack.ts): another would be an index of its own.
VECTORS = "s3vectors-1"
# A query's filter: the project (1 constraint), and each document at its version (2).
QUERY_DOCUMENTS = (MAX_FILTER_CONSTRAINTS - 1) // 2
# Queries one search makes at once (a group of documents each); the rest is the cursor's.
QUERY_BATCHES = 4
# Nearest chunks read per result asked for: several chunks of one segment are one result.
POOL = 3
# Chunks embedded and put at once: the worker holds this many vectors, not the document's.
WRITE_BLOCK = SHARD_SIZE * 4
Embedding = Callable[[str, str], list[float]]
Candidate = tuple[float, Document, dict[str, Any]]


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _prefix(project: str, document: str, version: int) -> str:
    return content_prefix(project, document, version) + "/search"


def _ledger(project: str, document: str, version: int) -> str:
    return _prefix(project, document, version) + "/vectors.json"


def _key(project: str, document: str, version: int, chunk: int) -> str:
    # The project too: one index holds every project's, and a key of another project's
    # document of the same id must be another key (written over, or deleted with it).
    return f"{project}#{document}#{version}#{chunk}"


def _terms(text: str) -> set[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return set(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))


def _context(name: str, title: str, summary: str, segment_summary: str) -> str:
    # What a chunk is embedded with, and what its literal score reads beside it.
    return " · ".join([name, title, summary[:600], segment_summary[:500]])[:1400]


def _pack(vector: list[float], dimension: int) -> str:
    return base64.b64encode(struct.pack(f"<{dimension}f", *vector)).decode()


def _unpack(value: str, dimension: int) -> list[float]:
    raw = base64.b64decode(value, validate=True)
    if len(raw) != dimension * 4:
        raise ValueError("Invalid stored embedding")
    vector = list(struct.unpack(f"<{dimension}f", raw))
    if not all(math.isfinite(value) for value in vector):
        raise ValueError("Invalid stored embedding values")
    return vector


def _whole(value: Any) -> int | None:
    """A metadata number as an int: the index returns JSON numbers, 3 or 3.0 alike."""
    if type(value) is int:
        return value
    if type(value) is float and value.is_integer():
        return int(value)
    return None


def _searchable(document: Document) -> bool:
    return bool(
        document.status == "analyzed"
        and document.analysis_version
        and document.search_indexed
        and document.search_index == VECTORS
    )


@dataclass
class DocumentSearch:
    documents: DocumentRepository
    files: DocumentFiles
    embed: Embedding
    model: str
    vectors: VectorIndex
    dimensions: int = 1024

    def _vector(self, text: str, purpose: str) -> list[float]:
        vector = self.embed(text, purpose)
        if len(vector) != self.dimensions or not all(math.isfinite(value) for value in vector):
            raise ValueError("Invalid embedding dimensions")
        return vector

    # Indexing (the worker).

    def index(self, document: Document, analysis: DocumentAnalysis, segments: list[Segment]) -> str:
        """Puts the version's vectors (and, for one release, its shards); returns what
        the document's record is to say of its index (`search_index`)."""
        if (document.project_id, document.id) != (analysis.project_id, analysis.document_id):
            raise ValueError("Document index scope differs from the analysis")
        if "#" in document.project_id + document.id:
            raise ValueError("A project and document id name their vectors' keys")
        project, version = document.project_id, analysis.version
        entries = []
        for segment in segments:
            source_hash = _hash(segment.text)
            context = _context(
                document.name,
                segment.title,
                analysis.summary,
                segment.analysis.summary if segment.analysis else "",
            )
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
        # Written before any vector: what deleting them takes, a run that stops included.
        self._write_ledger(project, document.id, version, len(entries))
        prefix = _prefix(project, document.id, version)

        def embedded(entry: dict[str, Any]) -> list[float]:
            return self._vector(entry["context"] + "\n" + entry["text"], "GENERIC_INDEX")

        with ThreadPoolExecutor(max_workers=8) as pool:
            for offset in range(0, len(entries), WRITE_BLOCK):
                block = entries[offset : offset + WRITE_BLOCK]
                vectors = list(pool.map(embedded, block))
                self.vectors.put(
                    [
                        self._stored(project, document.id, version, offset + n, entry, vector)
                        for n, (entry, vector) in enumerate(zip(block, vectors, strict=True))
                    ]
                )
                # Expand, for one release: the shards the release before searches.
                for at in range(0, len(block), SHARD_SIZE):
                    shard = [
                        {**entry, "vector": _pack(vector, self.dimensions)}
                        for entry, vector in zip(
                            block[at : at + SHARD_SIZE], vectors[at : at + SHARD_SIZE], strict=True
                        )
                    ]
                    self.files.put_json(
                        f"{prefix}/{(offset + at) // SHARD_SIZE:05d}.json",
                        json.dumps(shard, ensure_ascii=False, separators=(",", ":")),
                    )
        self.files.put_json(
            f"{prefix}/manifest.json",
            json.dumps(
                {
                    "format": FORMAT,
                    "project_id": project,
                    "document_id": document.id,
                    "analysis_version": version,
                    "model": self.model,
                    "dimensions": self.dimensions,
                    "shards": math.ceil(len(entries) / SHARD_SIZE),
                    "chunks": len(entries),
                }
            ),
        )
        return VECTORS

    @staticmethod
    def _stored(
        project: str,
        document: str,
        version: int,
        chunk: int,
        entry: dict[str, Any],
        vector: list[float],
    ) -> StoredVector:
        return StoredVector(
            key=_key(project, document, version, chunk),
            data=vector,
            metadata={
                "project_id": project,
                "document_id": document,
                "analysis_version": version,
                "segment": entry["segment"],
                "start": entry["start"],
                "end": entry["end"],
                "source_sha256": entry["source_sha256"],
            },
        )

    def _write_ledger(self, project: str, document: str, version: int, chunks: int) -> None:
        self.files.put_json(
            _ledger(project, document, version),
            json.dumps(
                {
                    "format": VECTORS,
                    "project_id": project,
                    "document_id": document,
                    "analysis_version": version,
                    "model": self.model,
                    "dimensions": self.dimensions,
                    "chunks": chunks,
                    "retired": False,
                }
            ),
        )

    def backfill(self, document: Document) -> int | None:
        """Loads the vectors an earlier release kept in the current version's shards into
        the index, embedding nothing again: how many, or None when there is nothing to
        load (not analyzed, not indexed, or in the index already). The caller then marks
        the record, only while the version is still the one loaded (knoria_ops)."""
        if (
            document.status != "analyzed"
            or not document.analysis_version
            or not document.search_indexed
            or document.search_index == VECTORS
        ):
            return None
        project, version = document.project_id, document.analysis_version
        prefix = _prefix(project, document.id, version)
        manifest = json.loads(self.files.get_json(f"{prefix}/manifest.json"))
        expected = {
            "format": FORMAT,
            "project_id": project,
            "document_id": document.id,
            "analysis_version": version,
            "model": self.model,
            "dimensions": self.dimensions,
        }
        if any(manifest.get(k) != v for k, v in expected.items()):
            raise ValueError("The shards are of another document, version or model")
        chunks, shards = manifest.get("chunks"), manifest.get("shards")
        if (
            type(chunks) is not int
            or not 0 <= chunks <= MAX_CHUNKS
            or type(shards) is not int
            or shards != math.ceil(chunks / SHARD_SIZE)
        ):
            raise ValueError("Invalid document index manifest")
        self._write_ledger(project, document.id, version, chunks)
        loaded = 0
        for at in range(shards):
            entries = json.loads(self.files.get_json(f"{prefix}/{at:05d}.json"))
            if not isinstance(entries, list) or len(entries) > SHARD_SIZE:
                raise ValueError("Invalid document index shard")
            self.vectors.put(
                [
                    self._stored(
                        project,
                        document.id,
                        version,
                        at * SHARD_SIZE + n,
                        entry,
                        _unpack(entry["vector"], self.dimensions),
                    )
                    for n, entry in enumerate(entries)
                ]
            )
            loaded += len(entries)
        if loaded != chunks:
            raise ValueError("The shards hold another count than their manifest")
        return loaded

    # Deleting: the worker after a publish and erasing a project, the API deleting one.

    def _drop(self, project: str, document: str, version: int) -> int:
        key = _ledger(project, document, version)
        if self.files.stat(key) is None:
            return 0
        ledger = json.loads(self.files.get_json(key))
        if (
            ledger.get("project_id"),
            ledger.get("document_id"),
            ledger.get("analysis_version"),
        ) != (project, document, version):
            raise ValueError("A vector ledger is of another document or version")
        chunks = ledger.get("chunks")
        if type(chunks) is not int or not 0 <= chunks <= MAX_CHUNKS:
            raise ValueError("Invalid vector ledger")
        if ledger.get("retired"):
            return 0
        if chunks:
            self.vectors.delete([_key(project, document, version, n) for n in range(chunks)])
        self.files.put_json(key, json.dumps({**ledger, "retired": True}))
        return chunks

    @staticmethod
    def _attempts(document: Document) -> range:
        # Every analysis attempt has a version of its own, from 1 (DocumentPipeline.prepare).
        return range(1, max(document.processing_version, document.analysis_version or 0) + 1)

    def retire(self, document: Document, published: int) -> int:
        """Deletes the vectors of the versions before `published`, the one just made
        current (searches filter by it, so none of theirs is read once it is): how many."""
        return sum(
            self._drop(document.project_id, document.id, version)
            for version in self._attempts(document)
            if version < published
        )

    def forget(self, document: Document) -> int:
        """Deletes every vector of the document, before its files and record go: how many."""
        return sum(
            self._drop(document.project_id, document.id, version)
            for version in self._attempts(document)
        )

    # Searching: the API and MCP.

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
        searchable = [d for d in documents if _searchable(d)]
        unavailable = [d.id for d in documents if not _searchable(d)]
        batches = [
            searchable[at : at + QUERY_DOCUMENTS]
            for at in range(0, len(searchable), QUERY_DOCUMENTS)
        ]
        identity = _hash(
            json.dumps(
                [
                    VECTORS,
                    project,
                    query,
                    document_id,
                    self.model,
                    self.dimensions,
                    [
                        (d.id, d.analysis_version, d.status, d.search_indexed, d.search_index)
                        for d in documents
                    ],
                ],
                ensure_ascii=False,
            )
        )
        at = 0
        if cursor:
            try:
                if len(cursor) > 2000:
                    raise ValueError
                value = json.loads(base64.urlsafe_b64decode(cursor))
                if (
                    not isinstance(value, dict)
                    or value.get("identity") != identity
                    or type(value.get("batch")) is not int
                    or not 0 < value["batch"] < len(batches)
                ):
                    raise ValueError
                at = value["batch"]
            except (ValueError, TypeError, KeyError) as error:
                raise ValueError("Search sources changed or the cursor is invalid") from error
        if not batches:
            return {
                "mode": "semantic",
                "matches": [],
                "next_cursor": "",
                "incomplete": bool(documents),
                "unavailable_documents": sorted(set(unavailable)),
            }
        vector = self._vector(query, "TEXT_RETRIEVAL")
        scanned = batches[at : at + QUERY_BATCHES]
        top_k = min(MAX_TOP_K, limit * POOL)
        with ThreadPoolExecutor(max_workers=QUERY_BATCHES) as pool:
            answered = list(
                pool.map(lambda batch: self._nearest(project, batch, vector, top_k), scanned)
            )
        candidates = sorted(
            (hit for hits in answered for hit in hits), key=lambda hit: hit[0], reverse=True
        )[: limit * POOL]
        matches, changed = self._matches(project, query, candidates, limit)
        unavailable += changed
        following = at + len(scanned)
        next_cursor = ""
        if following < len(batches):
            next_cursor = base64.urlsafe_b64encode(
                json.dumps({"identity": identity, "batch": following}).encode()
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

    def _nearest(
        self, project: str, batch: list[Document], vector: list[float], top_k: int
    ) -> list[Candidate]:
        """The nearest chunks of these documents, each at its current version: the index
        filters, and what it returns is checked to be what it was asked for."""
        allowed = {d.id: d for d in batch}
        expression = {
            "$and": [
                {"project_id": project},
                {
                    "$or": [
                        {"$and": [{"document_id": d.id}, {"analysis_version": d.analysis_version}]}
                        for d in batch
                    ]
                },
            ]
        }
        found = []
        for hit in self.vectors.query(vector, expression, top_k):
            placed = _placed(project, allowed, hit)
            if placed is None:
                log.error("document vectors: a hit outside its query's filter was dropped")
                continue
            found.append((1 - hit.distance, *placed))
        return found

    def _matches(
        self, project: str, query: str, candidates: list[Candidate], limit: int
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """The candidates scored with their literal overlap and cited from their segments
        as they are now; and the documents whose source changed since they were indexed."""
        wanted = {(d.id, entry["segment"]): d for _, d, entry in candidates}

        def read(item: tuple[tuple[str, int], Document]) -> Segment:
            (document_id, index), document = item
            return load_segment(self.files, project, document_id, index, document.content_version)

        with ThreadPoolExecutor(max_workers=8) as pool:
            segments = dict(zip(wanted, pool.map(read, wanted.items()), strict=True))
        terms = _terms(query)
        changed: list[str] = []
        scored = []
        for semantic, document, entry in candidates:
            segment = segments[(document.id, entry["segment"])]
            if _hash(segment.text) != entry["source_sha256"]:
                changed.append(document.id)
                continue
            if not 0 <= entry["start"] < entry["end"] <= len(segment.text):
                raise ValueError("Index evidence exceeds its source")
            context = _context(
                document.name,
                segment.title,
                document.summary,
                segment.analysis.summary if segment.analysis else "",
            )
            text = segment.text[entry["start"] : entry["end"]]
            lexical = len(terms & _terms(context + " " + text)) / max(1, len(terms))
            scored.append((semantic * 0.8 + lexical * 0.2, document, entry, segment))
        # Ties keep one order: the document, then the place in it.
        scored.sort(key=lambda s: (-s[0], s[1].id, s[2]["segment"], s[2]["start"]))
        matches: list[dict[str, Any]] = []
        seen = set()
        for score, document, entry, segment in scored:
            key = (document.id, entry["segment"])
            if key in seen:
                continue
            start, end = entry["start"], min(entry["end"], entry["start"] + 600)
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
        return matches, changed


def _placed(
    project: str, allowed: dict[str, Document], hit: VectorHit
) -> tuple[Document, dict[str, Any]] | None:
    """The document and place a hit is of, when it is of one the query allowed at its
    version; None otherwise."""
    meta = hit.metadata
    named = meta.get("document_id")
    document = allowed.get(named) if isinstance(named, str) else None
    place = {k: _whole(meta.get(k)) for k in ("segment", "start", "end")}
    if (
        document is None
        or meta.get("project_id") != project
        or _whole(meta.get("analysis_version")) != document.analysis_version
        or not hit.key.startswith(f"{project}#{document.id}#{document.analysis_version}#")
        or any(v is None for v in place.values())
        or not isinstance(meta.get("source_sha256"), str)
        or not math.isfinite(hit.distance)
    ):
        return None
    return document, {**place, "source_sha256": meta["source_sha256"]}
