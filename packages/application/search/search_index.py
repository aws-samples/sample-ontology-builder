"""The search index (OpenSearch Serverless, adapters.persistence.search_index): what the
document and knowledge searches ask of it, each capability on its own so a role is handed
only the ones it is granted, and the in-memory stand-in local runs and the tests use.

A search is two retrievals of the same records under the same server-decided filter: words
(BM25 over the text fields) and meaning (k-NN over the record's vector). They come back as
two orders; core.search.fusion joins them. The filter is a small structured language the
adapter translates, so no query DSL reaches the application, core or a model.

A record's filter fields are written by the server from the source it describes (project,
document version, the tables and columns a knowledge item needs); a caller's or a model's
words never choose them. The stand-in refuses what the service would: a test that passes
on it sends nothing the service turns down.
"""

import logging
import math
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from core.query.linking import Bm25, tokens

log = logging.getLogger(__name__)

# The indexes, each of one schema (the adapter's mappings): another schema is another name.
DOCUMENTS = "documents-v1"
KNOWLEDGE = "knowledge-v1"
INDEXES = (DOCUMENTS, KNOWLEDGE)
# One page of one retriever; more is a smaller question.
MAX_SIZE = 200
# Values one filter may compare (a terms clause's list, summed over the filter).
MAX_FILTER_VALUES = 10_000
MAX_KEY = 512


# The filter language: equality, membership, all, any, not. Values are strings or ints.


@dataclass(frozen=True)
class Eq:
    field: str
    value: str | int


@dataclass(frozen=True)
class In:
    field: str
    values: tuple[str | int, ...]


@dataclass(frozen=True)
class All:
    parts: tuple[Filter, ...]


@dataclass(frozen=True)
class AnyOf:
    parts: tuple[Filter, ...]


@dataclass(frozen=True)
class Not:
    part: Filter


Filter = Eq | In | All | AnyOf | Not


def values_in(expression: Filter) -> int:
    match expression:
        case Eq():
            return 1
        case In(values=values):
            return len(values)
        case All(parts=parts) | AnyOf(parts=parts):
            return sum(values_in(p) for p in parts)
        case Not(part=part):
            return values_in(part)
    raise TypeError("Not a filter")


def holds(expression: Filter, fields: Mapping[str, Any]) -> bool:
    """Whether a record's fields pass the filter. A list field passes Eq/In when any of its
    values does (as a keyword array does in the service): a filter that must hold for every
    value of a list says so with Not(In(...)) over the values that are refused."""

    def values(name: str) -> list[Any]:
        value = fields.get(name)
        return value if isinstance(value, list) else ([] if value is None else [value])

    match expression:
        case Eq(field=name, value=value):
            return value in values(name)
        case In(field=name, values=wanted):
            return any(v in wanted for v in values(name))
        case All(parts=parts):
            return all(holds(p, fields) for p in parts)
        case AnyOf(parts=parts):
            return any(holds(p, fields) for p in parts)
        case Not(part=part):
            return not holds(part, fields)
    raise TypeError("Not a filter")


@dataclass(frozen=True)
class SearchRecord:
    """One searchable record: its id (idempotent: putting it again replaces it), its fields
    (filter fields, stored fields, text fields), and its vector."""

    key: str
    fields: Mapping[str, Any]
    vector: Sequence[float] | None = None


@dataclass(frozen=True)
class SearchQuery:
    filter: Filter
    # The words searched, in `text_fields` (BM25); none: no word retrieval.
    text: str = ""
    text_fields: tuple[str, ...] = ()
    # Exact values searched in keyword fields (an alias as written): a separate retrieval.
    exact: tuple[str, ...] = ()
    exact_fields: tuple[str, ...] = ()
    # The question's vector (k-NN); none: no meaning retrieval.
    vector: Sequence[float] | None = None
    size: int = 20


@dataclass(frozen=True)
class SearchHit:
    key: str
    score: float
    fields: Mapping[str, Any]


@dataclass(frozen=True)
class SearchResult:
    """Each retrieval's hits, best first. A retrieval not asked for is empty."""

    words: list[SearchHit] = field(default_factory=list)
    meaning: list[SearchHit] = field(default_factory=list)
    exact: list[SearchHit] = field(default_factory=list)


Put = Callable[[str, list[SearchRecord]], None]
Delete = Callable[[str, list[str]], None]
Search = Callable[[str, SearchQuery], SearchResult]
# Whether every key is found by a search now: a write is ready once it is, not after a wait.
Visible = Callable[[str, list[str], Filter], bool]


def _refused(capability: str) -> Callable[..., Any]:
    def refuse(*_: Any) -> Any:
        raise PermissionError(f"This process does not {capability} the search index")

    return refuse


@dataclass(frozen=True)
class SearchIndex:
    """What one process may do to the index: the worker puts and deletes, the API searches
    and deletes (a document a person deletes), MCP and the answerer only search."""

    put: Put = field(default_factory=lambda: _refused("write"))
    delete: Delete = field(default_factory=lambda: _refused("delete"))
    search: Search = field(default_factory=lambda: _refused("search"))
    visible: Visible = field(default_factory=lambda: _refused("search"))
    # The values one filter may compare on this backend (S3 Vectors takes 100 constraints;
    # OpenSearch and LanceDB a list of any length): a caller with more says less.
    filter_values: int = MAX_FILTER_VALUES
    # Whether the document search keeps a `current` field on each record and searches by
    # it, not by the list of every document's version (a backend whose filters are small).
    marks_current: bool = False


def check_query(query: SearchQuery, dimension: int) -> None:
    if not 1 <= query.size <= MAX_SIZE:
        raise ValueError("A search asks for 1 to 200 hits")
    if values_in(query.filter) > MAX_FILTER_VALUES:
        raise ValueError("The filter compares more values than a query takes")
    if query.text and not query.text_fields:
        raise ValueError("Words are searched in named fields")
    if query.exact and not query.exact_fields:
        raise ValueError("Exact values are searched in named fields")
    if query.vector is not None and (
        len(query.vector) != dimension or not all(math.isfinite(v) for v in query.vector)
    ):
        raise ValueError("Query vector dimensions differ")


def check_record(record: SearchRecord, dimension: int) -> None:
    if not 1 <= len(record.key.encode()) <= MAX_KEY:
        raise ValueError("Invalid search record key")
    if record.vector is not None and (
        len(record.vector) != dimension or not all(math.isfinite(v) for v in record.vector)
    ):
        raise ValueError("Invalid search record vector")


class InMemorySearchIndex:
    """The index's stand-in: BM25 over the named text fields (the tokens core.query.linking
    cuts), cosine similarity over the vectors, the filter as the service applies it."""

    def __init__(
        self,
        dimension: int,
        *,
        filter_values: int = MAX_FILTER_VALUES,
        marks_current: bool = False,
    ) -> None:
        self.dimension = dimension
        self.filter_values = filter_values
        self.marks_current = marks_current
        self.items: dict[str, dict[str, SearchRecord]] = {name: {} for name in INDEXES}
        self.queries: list[tuple[str, SearchQuery]] = []
        self._lock = threading.Lock()

    def index(self) -> SearchIndex:
        return SearchIndex(
            put=self.put,
            delete=self.delete,
            search=self.search,
            visible=self.visible,
            filter_values=self.filter_values,
            marks_current=self.marks_current,
        )

    def _of(self, name: str) -> dict[str, SearchRecord]:
        if name not in self.items:
            raise ValueError(f"No search index {name}")
        return self.items[name]

    def put(self, name: str, records: list[SearchRecord]) -> None:
        for record in records:
            check_record(record, self.dimension)
        with self._lock:
            for record in records:
                self._of(name)[record.key] = record

    def delete(self, name: str, keys: list[str]) -> None:
        with self._lock:
            for key in keys:
                self._of(name).pop(key, None)

    def visible(self, name: str, keys: list[str], expression: Filter) -> bool:
        with self._lock:
            held = self._of(name)
            return all(k in held and holds(expression, held[k].fields) for k in keys)

    def search(self, name: str, query: SearchQuery) -> SearchResult:
        check_query(query, self.dimension)
        if values_in(query.filter) > self.filter_values:
            raise ValueError("The filter compares more values than this index takes")
        with self._lock:
            self.queries.append((name, query))
            found = [r for r in self._of(name).values() if holds(query.filter, r.fields)]
        words: list[SearchHit] = []
        if query.text:
            docs = {
                r.key: [t for f in query.text_fields for t in tokens(_text(r.fields.get(f)))]
                for r in found
            }
            scored = [(k, s) for k, s in Bm25(docs).rank(query.text) if s > 0] if docs else []
            by_key = {r.key: r for r in found}
            words = [SearchHit(k, s, dict(by_key[k].fields)) for k, s in scored[: query.size]]
        exact: list[SearchHit] = []
        if query.exact:
            wanted = set(query.exact)
            exact = [
                SearchHit(r.key, 1.0, dict(r.fields))
                for r in sorted(found, key=lambda r: r.key)
                if any(set(_list(r.fields.get(f))) & wanted for f in query.exact_fields)
            ][: query.size]
        meaning: list[SearchHit] = []
        if query.vector is not None:
            vector = list(query.vector)
            near = sorted(
                ((_cosine(vector, list(r.vector)), r) for r in found if r.vector is not None),
                key=lambda pair: (-pair[0], pair[1].key),
            )
            meaning = [SearchHit(r.key, s, dict(r.fields)) for s, r in near[: query.size]]
        return SearchResult(words=words, meaning=meaning, exact=exact)


def _text(value: Any) -> str:
    if isinstance(value, list):
        return " ".join(str(v) for v in value)
    return "" if value is None else str(value)


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else ([] if value is None else [value])


def _cosine(a: list[float], b: list[float]) -> float:
    norm = math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else 0.0


def found_now(visible: Callable[[], bool]) -> bool:
    """Whether a search finds the records now; a search that did not answer (a collection
    busy with the writes just made: three 4 s reads timed out after 6,007 records) is
    "not yet", asked again until the caller's deadline, not a failed write."""
    try:
        return visible()
    except Exception as error:
        log.warning("search.ready_unanswered error=%s", type(error).__name__)
        return False
