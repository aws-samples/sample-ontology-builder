"""Version-scoped hybrid retrieval over the document search index (OpenSearch Serverless).

Each document's analysis version is cut into chunks, embedded with its context (where it
is, what the page analysis read of its page — its summary, key information and what its
figures show — and the entities and sayings the analysis found in it), and put in
the index as `{project_id}#{document_id}#{analysis_version}#{chunk}`, with its project,
document, version (and collection) as filter fields and its place in the source (segment,
start, end, the segment's hash) beside them.
A search asks the index, filtered to the project and to each allowed document at its
current analysis version, for the chunks its words find (BM25, with Korean and Japanese
analyzers beside the standard one: in a chunk's text or its context) and those its meaning
finds (k-NN), under the same
filter; the two orders are joined by rank (core.search.fusion), never by adding scores of
different scales. Each version's last record is its card (segment CARD): what the document
is about (its name, summary and the things it names most), found by meaning in a second
query under the same filter; the documents in the cards' order are joined by rank with the
passages', each standing for its best passage. Every hit's segment is then read to check
its citation against the source as it is now.

A collection's documents (DocumentSource) are searched with the project's: the filter
names each searchable document at its current version, so a document a newer import
replaced or excluded keeps its records (its evidence stays readable) but is never returned.
An index whose filters are small (S3 Vectors: 100 values, SearchIndex.marks_current) is not
sent that list (801 versions on a 797-page import): each record keeps `current`, true once
its version is the published one (written so, or made so by promote just before the
publish), and the search filters by it; every hit is still checked against its document's
published version (_placed), so a record left current a moment too long is never returned.

Before the records are put, the version's ledger (`…/search/vectors.json`) says how many
there are: what deleting a document, a project, or the versions a newer one replaced
removes, a run that stopped half way included. A document is searched only once its record
says its chunks are in this index (`search_index`) and the index was seen to find them (a
search, not a wait): one indexed by an earlier release, or by a release rolled back to, is
said unavailable until it is loaded again (knoria_ops search-backfill), never searched as if
it were empty.

The shard files beside the ledger (`…/search/00000.json` and their manifest) keep each
chunk's vector: loading a version into another index (a new generation, the backfill) embeds
nothing again.
"""

import base64
import hashlib
import json
import logging
import math
import struct
import threading
import time
from collections import OrderedDict, defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from application.documents.document_store import (
    DocumentFiles,
    DocumentRepository,
    content_prefix,
    load_analysis,
    load_segment,
)
from application.search.search_index import (
    DOCUMENTS,
    MAX_SIZE,
    All,
    Eq,
    Filter,
    In,
    Not,
    SearchHit,
    SearchIndex,
    SearchQuery,
    SearchRecord,
    found_now,
)
from core.documents.model import Document, DocumentAnalysis, Evidence, Segment
from core.search.fusion import fuse

log = logging.getLogger(__name__)

SHARD_SIZE = 64
CHUNK_SIZE = 2000
OVERLAP = 200
# A chunk's context: its page's reading and its concepts, each bounded, and all of it.
READING_CHARS = 2000
CONCEPT_CHARS = 1500
CONTEXT_CHARS = 4000
MAX_CHUNKS = 10_000
# A version's last record is its card (_card): no segment's, segment CARD.
CARD = -1
CARD_ENTITIES = 12
# Documents the cards rank for one search, per result asked for.
CARD_POOL = 4
# The shards' format: each chunk with its vector (what loading another index reads).
FORMAT = "document-search-1"
# What Document.search_index says once the version's chunks are in the index and a search
# finds them. The index is of one model and dimension (adapters' mapping): another model or
# dimension would be an index, and a value here, of its own.
INDEXED = "opensearch-1"
# Chunks read per result asked for, of each retrieval: several chunks of one segment are
# one result.
POOL = 3
# How long the worker waits for a version's chunks to be found by a search (the index's
# refresh: 5 s by default, more under load), checking every READY_POLL_S.
READY_WAIT_S = 120
READY_POLL_S = 2
# Keys a readiness check asks for: the first and last of each block, at most this many.
READY_SAMPLE = 50
# Chunks embedded and put at once: the worker holds this many vectors, not the document's.
WRITE_BLOCK = SHARD_SIZE * 4
# Exact query vectors only, never source visibility or result sets. This small
# process-local cache lets pagination reuse one embedding without persisting text.
QUERY_VECTOR_CACHE_SIZE = 32
QUERY_VECTOR_TTL_S = 300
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


def _reading(segment: Segment) -> str:
    """What the page analysis read of a segment: its summary, what one would look for on
    it, and what its figures show (a chart's values are in no text of the page)."""
    read = segment.analysis
    if read is None:
        return ""
    figures = [" ".join(x for x in (f.title, f.description, *f.facts) if x) for f in read.figures]
    return " · ".join(x for x in (read.summary, *read.key_information, *figures) if x)


def _found_in(analysis: DocumentAnalysis) -> dict[int, list[tuple[int, int, str]]]:
    """Each segment's things and sayings the analysis found, where each is in it: every
    entity's mention (its name and aliases), every definition or rule's quote."""
    found: dict[int, list[tuple[int, int, str]]] = defaultdict(list)
    for e in analysis.entities:
        named = " ".join([e.name, *e.aliases])
        for m in e.mentions:
            found[m.segment].append((m.start, m.end, named))
    for st in analysis.statements:
        said = f"{st.term}: {st.text}" if st.term else st.text
        found[st.evidence.segment].append((st.evidence.start, st.evidence.end, said))
    return found


def _concepts(found: list[tuple[int, int, str]], start: int, end: int) -> list[str]:
    """Of a segment's things and sayings (_found_in), those in the chunk [start, end)."""
    return list(dict.fromkeys(text for at, to, text in found if at < end and start < to))


def _cards(document: Document, analysis: DocumentAnalysis) -> list[str]:
    """What the document is about, one text a language its summary is said in: its name,
    its summary in that language, and the things it names most (its entities by how often
    it mentions them; a name is not translated). The base language's first, then each of
    the project's other languages its summary has a form fitting its words now in
    (core.documents.texts: written when it is published, or filled later). Found by meaning
    as the document's own records (CARD), they rank the documents for a question beside
    the passages: a page whose words are English is found by what it is about in the
    language the question is asked in (2026-11-28: R set MRR 0.70 -> 0.87)."""
    from core.knowledge.forms import basis

    named = sorted(analysis.entities, key=lambda e: -len(e.mentions))[:CARD_ENTITIES]
    names = " · ".join(e.name for e in named)
    now = basis("", analysis.summary, ())
    said = [
        analysis.summary,
        *(
            form.description
            for _, form in sorted(analysis.summary_i18n.items())
            if form.basis == now and form.description.strip()
        ),
    ]
    return list(
        dict.fromkeys(
            "\n".join(x for x in (document.name, summary, names) if x)[:CONTEXT_CHARS]
            for summary in said
        )
    )


def _context(
    document: Document, title: str, summary: str, reading: str, concepts: list[str]
) -> str:
    # What a chunk is embedded with and what its words are found in beside its text: where
    # it is, what the page analysis read of its page, and the concepts found in it. A
    # collection's document leads with its folder: one file name is often several
    # folders' (the path is structure; nothing is read into its names). The chunk's
    # evidence stays its own text: these words only find it.
    folder = document.source.path.rpartition("/")[0] if document.source else ""
    place = " · ".join([*([folder] if folder else []), document.name, title, summary[:400]])
    return "\n".join(
        x for x in (place, reading[:READING_CHARS], " · ".join(concepts)[:CONCEPT_CHARS]) if x
    )[:CONTEXT_CHARS]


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
    """A stored number as an int: the index returns JSON numbers, 3 or 3.0 alike."""
    if type(value) is int:
        return value
    if type(value) is float and value.is_integer():
        return int(value)
    return None


def _searchable(document: Document, marker: str = INDEXED) -> bool:
    return bool(
        document.status == "analyzed"
        and document.analysis_version
        and document.search_indexed
        and document.search_index == marker
    )


def _version(document_id: str, version: int) -> str:
    return f"{document_id}#{version}"


@dataclass
class DocumentSearch:
    documents: DocumentRepository
    files: DocumentFiles
    embed: Embedding
    model: str
    index_records: SearchIndex
    dimensions: int = 1024
    # Seconds a version's chunks may take to be found once written; the tests' stand-in
    # finds them at once.
    ready_wait_s: float = READY_WAIT_S
    # What a record says once its chunks are in this index (the install's backend:
    # adapters/persistence/search_backends.marker): a record another index holds is
    # unavailable here until it is loaded (knoria_ops search-backfill).
    indexed_as: str = INDEXED
    # A collection's searchable documents (Collections.searchable): its published ones and
    # those its running import has analyzed so far.
    collection_documents: Callable[[str, str], list[Document]] | None = None
    _query_vectors: OrderedDict[tuple[str, str, int, str], tuple[float, tuple[float, ...]]] = field(
        default_factory=OrderedDict, init=False, repr=False, compare=False
    )
    _query_vector_lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, repr=False, compare=False
    )
    _query_embed: Embedding | None = field(default=None, init=False, repr=False, compare=False)

    def _vector(self, text: str, purpose: str) -> list[float]:
        vector = self.embed(text, purpose)
        if len(vector) != self.dimensions or not all(math.isfinite(value) for value in vector):
            raise ValueError("Invalid embedding dimensions")
        return vector

    def _query_vector(self, project: str, query: str) -> list[float]:
        key = (project, self.model, self.dimensions, _hash(query))
        embed = self.embed
        now = time.monotonic()
        with self._query_vector_lock:
            if self._query_embed is not self.embed:
                self._query_vectors.clear()
                self._query_embed = self.embed
            cached = self._query_vectors.get(key)
            if cached is not None and now - cached[0] < QUERY_VECTOR_TTL_S:
                self._query_vectors.move_to_end(key)
                return list(cached[1])
        vector = self._vector(query, "TEXT_RETRIEVAL")
        with self._query_vector_lock:
            if self._query_embed is embed and self.embed is embed:
                self._query_vectors[key] = (time.monotonic(), tuple(vector))
                self._query_vectors.move_to_end(key)
                while len(self._query_vectors) > QUERY_VECTOR_CACHE_SIZE:
                    self._query_vectors.popitem(last=False)
        return vector

    # Indexing (the worker).

    def index(self, document: Document, analysis: DocumentAnalysis, segments: list[Segment]) -> str:
        """Puts the version's chunks and their shards, and waits until a search finds
        them; returns what the document's record is to say of its index (`search_index`)."""
        if (document.project_id, document.id) != (analysis.project_id, analysis.document_id):
            raise ValueError("Document index scope differs from the analysis")
        if "#" in document.project_id + document.id:
            raise ValueError("A project and document id name their vectors' keys")
        project, version = document.project_id, analysis.version
        entries: list[dict[str, Any]] = []
        found = _found_in(analysis)
        for segment in segments:
            source_hash = _hash(segment.text)
            reading = _reading(segment)
            for start in range(0, len(segment.text), CHUNK_SIZE - OVERLAP):
                text = segment.text[start : start + CHUNK_SIZE]
                if start and len(segment.text) <= start + OVERLAP:
                    break  # all of it in the chunk before's overlap: nothing new to find
                if not text.strip():
                    continue
                context = _context(
                    document,
                    segment.title,
                    analysis.summary,
                    reading,
                    _concepts(found[segment.index], start, start + len(text)),
                )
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
        cards = _cards(document, analysis)
        if len(entries) + len(cards) > MAX_CHUNKS:
            raise ValueError("The document exceeds the semantic index bound")
        # Last, its cards: no source text's hash, so a release before cards drops a hit of
        # one (_placed) rather than read a segment of it.
        entries += [
            {"segment": CARD, "start": 0, "end": len(card), "text": card, "context": ""}
            for card in cards
        ]
        # Written before any vector: what deleting them takes, a run that stops included.
        self._write_ledger(project, document.id, version, len(entries))
        prefix = _prefix(project, document.id, version)

        def embedded(entry: dict[str, Any]) -> list[float]:
            if entry["segment"] == CARD:
                return self._vector(entry["text"], "GENERIC_INDEX")
            return self._vector(entry["context"] + "\n" + entry["text"], "GENERIC_INDEX")

        sample: list[str] = []
        # A version analyzed again is current as it is written; a new one, once promoted.
        current = self._current(version == document.analysis_version)
        with ThreadPoolExecutor(max_workers=8) as pool:
            for offset in range(0, len(entries), WRITE_BLOCK):
                block = entries[offset : offset + WRITE_BLOCK]
                vectors = list(pool.map(embedded, block))
                self.index_records.put(
                    DOCUMENTS,
                    [
                        self._record(document, version, offset + n, entry, vector, current)
                        for n, (entry, vector) in enumerate(zip(block, vectors, strict=True))
                    ],
                )
                sample += [
                    _key(project, document.id, version, offset),
                    _key(project, document.id, version, offset + len(block) - 1),
                ]
                # The shards: each chunk with its vector, what another index loads.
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
        self._ready(document, version, sample, current=current)
        return self.indexed_as

    def _ready(
        self, document: Document, version: int, keys: list[str], *, current: bool | None = None
    ) -> None:
        """Waits until a search under the version's own filter finds its chunks: a version
        is never said searchable on the strength of a write alone. `current`: as the
        records were put (an index that searches by it finds them so)."""
        keys = list(dict.fromkeys(keys))[:READY_SAMPLE]
        if not keys:
            return
        scope = All(
            (
                Eq("project_id", document.project_id),
                Eq("document_version", _version(document.id, version)),
                *((Eq("current", current),) if current is not None else ()),
            )
        )
        deadline = time.monotonic() + self.ready_wait_s
        while not found_now(lambda: self.index_records.visible(DOCUMENTS, keys, scope)):
            if time.monotonic() >= deadline:
                raise TimeoutError("The document's chunks were not found by a search in time")
            time.sleep(READY_POLL_S)

    def reindex(self, document: Document) -> str:
        """Puts the vectors of the document's published version again, from what it was
        analyzed into (no model reads it again): one whose vectors a collection's publish
        deleted (Collections.retire), included again by a later import."""
        if document.status != "analyzed" or not document.analysis_version:
            raise ValueError("Only an analyzed document is indexed again")
        analysis = load_analysis(
            self.files, document.project_id, document.id, document.analysis_version
        )
        segments = [
            load_segment(self.files, document.project_id, document.id, i, document.content_version)
            for i in range(document.segments)
        ]
        return self.index(document, analysis, segments)

    def cards_current(self, document: Document) -> bool:
        """Whether the current version's records end with the cards its analysis says now
        (_cards): one indexed before cards were, or before its summary was said in a
        language the project has, has others until it is indexed again (knoria_ops
        search-cards; a document translation round does it)."""
        if not document.analysis_version:
            return False
        version = document.analysis_version
        prefix = _prefix(document.project_id, document.id, version)
        manifest = json.loads(self.files.get_json(f"{prefix}/manifest.json"))
        shards = manifest.get("shards")
        if type(shards) is not int or shards < 1:
            return False
        # The cards are a version's last few records: in its last shard, or its last two.
        last: list[dict[str, Any]] = []
        for at in range(max(0, shards - 2), shards):
            last += json.loads(self.files.get_json(f"{prefix}/{at:05d}.json"))
        stored = []
        for entry in reversed(last):
            if entry.get("segment") != CARD:
                break
            stored.insert(0, entry.get("text"))
        analysis = load_analysis(self.files, document.project_id, document.id, version)
        return bool(stored) and stored == _cards(document, analysis)

    def _current(self, current: bool) -> bool | None:
        """What a record says of `current`: on an index that searches by it, else nothing."""
        return current if self.index_records.marks_current else None

    @staticmethod
    def _record(
        document: Document,
        version: int,
        chunk: int,
        entry: dict[str, Any],
        vector: list[float],
        current: bool | None = None,
    ) -> SearchRecord:
        project = document.project_id
        collection = {"collection_id": document.source.collection_id} if document.source else {}
        return SearchRecord(
            key=_key(project, document.id, version, chunk),
            vector=vector,
            fields={
                "project_id": project,
                "document_id": document.id,
                "document_version": _version(document.id, version),
                **collection,
                "analysis_version": version,
                "segment": entry["segment"],
                "start": entry["start"],
                "end": entry["end"],
                **({"source_sha256": entry["source_sha256"]} if "source_sha256" in entry else {}),
                "text": entry["text"],
                "context": entry["context"],
                **({"current": current} if current is not None else {}),
            },
        )

    def _write_ledger(self, project: str, document: str, version: int, chunks: int) -> None:
        self.files.put_json(
            _ledger(project, document, version),
            json.dumps(
                {
                    "format": self.indexed_as,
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
        """Loads the chunks and vectors an earlier release kept in the current version's
        shards into the index, embedding nothing again: how many, or None when there is
        nothing to load (not analyzed, not indexed, or in the index already). The caller
        then marks the record, only while the version is still the one loaded (knoria_ops)."""
        if (
            document.status != "analyzed"
            or not document.analysis_version
            or not document.search_indexed
            or document.search_index == self.indexed_as
        ):
            return None
        return self._load(document, document.analysis_version, current=True)

    def promote(self, document: Document, version: int) -> int:
        """Makes `version`'s records current, just before it is published: put again from
        its shards (no model reads it again) with `current` true, and found so. Nothing on
        an index that searches by the published versions' list. A failure fails the
        publish, which is run again: a version is never published unfound."""
        if not self.index_records.marks_current:
            return 0
        return self._load(document, version, current=True)

    def _load(self, document: Document, version: int, *, current: bool) -> int:
        """Puts the version's records from its shards, as they were embedded: how many."""
        project = document.project_id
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
        sample: list[str] = []
        for at in range(shards):
            entries = json.loads(self.files.get_json(f"{prefix}/{at:05d}.json"))
            if not isinstance(entries, list) or len(entries) > SHARD_SIZE:
                raise ValueError("Invalid document index shard")
            self.index_records.put(
                DOCUMENTS,
                [
                    self._record(
                        document,
                        version,
                        at * SHARD_SIZE + n,
                        entry,
                        _unpack(entry["vector"], self.dimensions),
                        self._current(current),
                    )
                    for n, entry in enumerate(entries)
                ],
            )
            if entries:
                sample += [
                    _key(project, document.id, version, at * SHARD_SIZE),
                    _key(project, document.id, version, at * SHARD_SIZE + len(entries) - 1),
                ]
            loaded += len(entries)
        if loaded != chunks:
            raise ValueError("The shards hold another count than their manifest")
        self._ready(document, version, sample, current=self._current(current))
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
            self.index_records.delete(
                DOCUMENTS, [_key(project, document, version, n) for n in range(chunks)]
            )
        self.files.put_json(key, json.dumps({**ledger, "retired": True}))
        return chunks

    @staticmethod
    def _attempts(document: Document) -> range:
        # Every analysis attempt has a version of its own, from 1 (DocumentPipeline.prepare).
        return range(1, max(document.processing_version, document.analysis_version or 0) + 1)

    def retire(self, document: Document, published: int) -> int:
        """Deletes the chunks of the versions before `published`, the one just made
        current (searches filter by it, so none of theirs is read once it is): how many."""
        return sum(
            self._drop(document.project_id, document.id, version)
            for version in self._attempts(document)
            if version < published
        )

    def forget(self, document: Document) -> int:
        """Deletes every chunk of the document, before its files and record go: how many."""
        return sum(
            self._drop(document.project_id, document.id, version)
            for version in self._attempts(document)
        )

    # Searching: the API and MCP.

    def _versions(
        self, searchable: list[Document], document_id: str | None, collection_id: str
    ) -> tuple[Filter, ...]:
        """What holds a search to the searchable documents at their published versions: the
        list of them, or, on an index searching by `current`, that and the one document or
        collection asked for (the hits are checked against the list all the same)."""
        if not self.index_records.marks_current:
            return (
                In(
                    "document_version",
                    tuple(_version(d.id, d.analysis_version or 0) for d in searchable),
                ),
            )
        return (
            Eq("current", True),
            *((Eq("document_id", document_id),) if document_id else ()),
            *((Eq("collection_id", collection_id),) if collection_id else ()),
        )

    def _dropped(self) -> None:
        if self.index_records.marks_current:
            # A record still current a moment past its publish, or of a document not
            # searchable now: the filter is wider than the list, the check is the list.
            log.info("document search: a hit not of a searchable version was dropped")
        else:
            log.error("document search: a hit outside its query's filter was dropped")

    def search(
        self,
        project: str,
        query: str,
        document_id: str | None = None,
        limit: int = 10,
        cursor: str = "",
        collection_id: str = "",
    ) -> dict[str, Any]:
        if not query.strip() or len(query) > 2000 or not 1 <= limit <= 20:
            raise ValueError("Invalid document search")
        if document_id:
            document = self.documents.get(project, document_id)
            if document is None or document.project_id != project:
                raise LookupError("Document not found")
            documents = [document]
        elif collection_id and self.collection_documents:
            documents = self.collection_documents(project, collection_id)
        else:
            documents = [d for d in self.documents.list(project) if d.project_id == project]
        if collection_id:
            documents = [
                d for d in documents if d.source and d.source.collection_id == collection_id
            ]
        documents = sorted(documents, key=lambda d: d.id)
        searchable = [d for d in documents if _searchable(d, self.indexed_as)]
        unavailable = [d.id for d in documents if not _searchable(d, self.indexed_as)]
        identity = _hash(
            json.dumps(
                [
                    self.indexed_as,
                    project,
                    query,
                    document_id,
                    collection_id,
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
        offset = 0
        if cursor:
            try:
                if len(cursor) > 2000:
                    raise ValueError
                value = json.loads(base64.urlsafe_b64decode(cursor))
                if (
                    not isinstance(value, dict)
                    or value.get("identity") != identity
                    or type(value.get("offset")) is not int
                    or not 0 < value["offset"] <= MAX_SIZE
                ):
                    raise ValueError
                offset = value["offset"]
            except (ValueError, TypeError, KeyError) as error:
                raise ValueError("Search sources changed or the cursor is invalid") from error
        if not searchable:
            return {
                "mode": "hybrid",
                "matches": [],
                "next_cursor": "",
                "incomplete": bool(documents),
                "unavailable_documents": sorted(set(unavailable)),
            }
        allowed = {d.id: d for d in searchable}
        # The page asked for and the ones before it: a cursor re-runs the same search.
        wanted = offset + limit
        size = min(MAX_SIZE, wanted * POOL)
        versions = self._versions(searchable, document_id, collection_id)
        vector = self._query_vector(project, query)
        passages = SearchQuery(
            filter=All((Eq("project_id", project), *versions, Not(Eq("segment", CARD)))),
            text=query,
            text_fields=("text", "context"),
            vector=vector,
            size=size,
        )
        # The documents by what each is about (its card, by meaning): one order more.
        cards = SearchQuery(
            filter=All((Eq("project_id", project), *versions, Eq("segment", CARD))),
            vector=vector,
            size=min(MAX_SIZE, wanted * CARD_POOL),
        )
        result = self.index_records.search(DOCUMENTS, passages)
        # After the passages, on the instance that answered them (two at once start a cold
        # one more often); one that does not answer leaves the passages as they are.
        try:
            carded = self.index_records.search(DOCUMENTS, cards).meaning
        except Exception as error:
            log.warning("document_search.cards_unanswered error=%s", type(error).__name__)
            carded = []
        candidates: dict[str, tuple[Document, dict[str, Any]]] = {}
        orders: dict[str, list[str]] = {"words": [], "meaning": []}
        for retrieval, hits in (("words", result.words), ("meaning", result.meaning)):
            for hit in hits:
                placed = _placed(project, allowed, hit)
                if placed is None:
                    self._dropped()
                    continue
                candidates[hit.key] = placed
                orders[retrieval].append(hit.key)
        # The passages in one order, each document's best before any one's next (as a page
        # shows them); and the documents by what each is about (their cards), each standing
        # for its best passage: a document no passage of which was found is not added by
        # its card alone. The two are joined by rank as the passages' two orders are:
        # what a document is about weighs as much as the words of its passages.
        found = by_document_turns(
            [(item.score, *candidates[item.key], item.key) for item in fuse(orders)]
        )
        best: dict[str, str] = {}
        for _, document, _, key in found:
            best.setdefault(document.id, key)
        about: list[str] = []
        for hit in carded:
            carded_document = _carded(project, allowed, hit)
            if carded_document is None:
                self._dropped()
                continue
            if (stands := best.get(carded_document.id)) is not None:
                about.append(stands)
        fused = fuse({"passages": [key for *_, key in found], "about": about})
        ranked = by_document_turns([(item.score, *candidates[item.key]) for item in fused])
        # One more than the page: whether another page follows.
        matches, changed = self._matches(project, ranked, wanted + 1)
        unavailable += changed
        page = matches[offset:wanted]
        next_cursor = ""
        if len(matches) > wanted and wanted < MAX_SIZE // POOL:
            next_cursor = base64.urlsafe_b64encode(
                json.dumps({"identity": identity, "offset": wanted}).encode()
            ).decode()
        # A result is never returned from a version that changed during the search.
        current_documents = (
            {
                document.id: document
                for document in self.documents.get_many(
                    project, list(dict.fromkeys(match["document_id"] for match in page))
                )
            }
            if page
            else {}
        )
        for match in page:
            current = current_documents.get(match["document_id"])
            if (
                current is None
                or current.status != "analyzed"
                or current.analysis_version != match["analysis_version"]
            ):
                raise ValueError("A document changed during search; restart the search")
        return {
            "mode": "hybrid",
            "matches": page,
            "next_cursor": next_cursor,
            "incomplete": bool(next_cursor or unavailable),
            "unavailable_documents": sorted(set(unavailable)),
        }

    def _matches(
        self, project: str, candidates: list[Candidate], limit: int
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """The candidates, in fused order, cited from their segments as they are now; and
        the documents whose source changed since they were indexed."""
        wanted = {(d.id, entry["segment"]): d for _, d, entry in candidates}

        def read(item: tuple[tuple[str, int], Document]) -> Segment:
            (document_id, index), document = item
            return load_segment(self.files, project, document_id, index, document.content_version)

        with ThreadPoolExecutor(max_workers=8) as pool:
            segments = dict(zip(wanted, pool.map(read, wanted.items()), strict=True))
        changed: list[str] = []
        matches: list[dict[str, Any]] = []
        seen = set()
        for score, document, entry in candidates:
            segment = segments[(document.id, entry["segment"])]
            if _hash(segment.text) != entry["source_sha256"]:
                changed.append(document.id)
                continue
            if not 0 <= entry["start"] < entry["end"] <= len(segment.text):
                raise ValueError("Index evidence exceeds its source")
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
                    "source": document.source.model_dump(mode="json") if document.source else None,
                    "locations": [location.model_dump() for location in segment.source_locations],
                    "evidence": evidence.model_dump(mode="json"),
                    # What it was found by beside its words: its place, its page as the
                    # analysis read it and the concepts in it (the analysis's words, not
                    # the document's; the evidence above is the document's).
                    "read_as": entry.get("context", "")[:1200],
                }
            )
            seen.add(key)
            if len(matches) >= limit:
                break
        return matches, changed


def by_document_turns[C: tuple[Any, ...]](ranked: list[C]) -> list[C]:
    """`ranked` (best first) with each document's best passage before any document's next:
    turn by turn, the documents in the order of their best. A few documents of many strong
    passages (a long spreadsheet the question's words fill) never push every other one
    out of a page (2026-11-28: a guide page that answered was 58th behind six files)."""
    turns: dict[str, list[C]] = {}
    for candidate in ranked:
        turns.setdefault(candidate[1].id, []).append(candidate)
    found: list[C] = []
    depth = 0
    while len(found) < len(ranked):
        found += [passages[depth] for passages in turns.values() if depth < len(passages)]
        depth += 1
    return found


def _carded(project: str, allowed: dict[str, Document], hit: SearchHit) -> Document | None:
    """The document a card hit is of, when it is a card of one the query allowed at its
    version; None otherwise."""
    fields = hit.fields
    named = fields.get("document_id")
    document = allowed.get(named) if isinstance(named, str) else None
    if (
        document is None
        or fields.get("project_id") != project
        or _whole(fields.get("analysis_version")) != document.analysis_version
        or not hit.key.startswith(f"{project}#{document.id}#{document.analysis_version}#")
        or _whole(fields.get("segment")) != CARD
        or not math.isfinite(hit.score)
    ):
        return None
    return document


def _placed(
    project: str, allowed: dict[str, Document], hit: SearchHit
) -> tuple[Document, dict[str, Any]] | None:
    """The document and place a hit is of, when it is of one the query allowed at its
    version; None otherwise."""
    fields = hit.fields
    named = fields.get("document_id")
    document = allowed.get(named) if isinstance(named, str) else None
    place = {k: _whole(fields.get(k)) for k in ("segment", "start", "end")}
    if (
        document is None
        or fields.get("project_id") != project
        or _whole(fields.get("analysis_version")) != document.analysis_version
        or not hit.key.startswith(f"{project}#{document.id}#{document.analysis_version}#")
        or any(v is None for v in place.values())
        or not isinstance(fields.get("source_sha256"), str)
        or not math.isfinite(hit.score)
    ):
        return None
    context = fields.get("context")
    return document, {
        **place,
        "source_sha256": fields["source_sha256"],
        "context": context if isinstance(context, str) else "",
    }
