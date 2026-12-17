"""The search index on Amazon S3 Vectors: one vector bucket of the install's, an index of
each kind (documents, knowledge) for each project, created by the worker the first time it
writes one. Each capability of application.search.search_index.SearchIndex is a class of
its own, as for OpenSearch and LanceDB, so each role runs and is granted only what it does.

Words are found by S3 Vectors' own full-text search (BM25) over the text fields, with the
analyzers measured best on our questions (the S3 Vectors comparison of 2026-11-30, the
same records and vectors as LanceDB's): a document's text and context by the Korean
analyzer (45 questions, MRR 0.852 against LanceDB's 0.759); a knowledge item's labels and
text by the Korean, the standard and the English ones summed (38 cases, recall 0.925 /
complete 0.789 against 0.931 / 0.789). A Japanese copy of each is kept and searched when
the question is written in Japanese. Meaning is the cosine k-NN of the record's vector,
its score 1 - the distance, as LanceDB's. Words, meaning and exact values come back as
three orders, asked at once; core.search.fusion ranks them together, as for the others.

A filter may compare at most FILTER_VALUES values (the service takes 100 constraints): a
search of many documents at their versions is a filter on `current`, which the document
search keeps on every record (SearchIndex.marks_current), not a list of every version.
"""

import logging
import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from adapters.persistence.search_index import DIMENSION, SearchUnavailable
from application.search.search_index import (
    DOCUMENTS,
    INDEXES,
    KNOWLEDGE,
    All,
    AnyOf,
    Eq,
    Filter,
    In,
    Not,
    SearchHit,
    SearchQuery,
    SearchRecord,
    SearchResult,
    check_query,
    check_record,
    holds,
)

# Who runs each call made here (packages/adapters/tests/test_aws_calls.py, aws-calls.txt).
RUNS_AS = {
    "S3VectorsPut": ("worker",),
    "S3VectorsDelete": ("worker", "api"),
    "S3VectorsVisible": ("worker",),
    "S3VectorsQuery": ("api", "mcp", "answerer", "worker"),
}
# The service's limits (docs: S3 Vectors limitations): constraints a filter holds, vectors
# a PutVectors/DeleteVectors and a GetVectors call carry, hits a page returns, characters
# a query text holds, full-text fields searched in one request.
SERVICE_CONSTRAINTS = 100
# What a filter of ours may compare: room is kept for the constraints a Not adds (a record
# without the field passes it, as in the other indexes).
FILTER_VALUES = 80
PUT_BATCH = 500
GET_BATCH = 100
PAGE = 100
MAX_QUERY_TEXT = 1024
MAX_TEXT_FIELDS = 10
READ_TIMEOUT_S = 5
WRITE_TIMEOUT_S = 60

# Each text field of an index and the copies it is searched as: (metadata key, analyzer;
# None the standard one). The field's own key holds its first analyzer's copy, which is
# what a hit says it is; the others are dropped from what a search returns.
TEXTS: dict[str, dict[str, tuple[tuple[str, str | None], ...]]] = {
    DOCUMENTS: {
        "text": (("text", "ko"), ("text__ja", "ja")),
        "context": (("context", "ko"), ("context__ja", "ja")),
    },
    KNOWLEDGE: {
        "labels": (
            ("labels", "ko"),
            ("labels__std", None),
            ("labels__en", "en"),
            ("labels__ja", "ja"),
        ),
        "text": (("text", "ko"), ("text__std", None), ("text__en", "en"), ("text__ja", "ja")),
    },
}
# Keyword lists also searched as written (an approved name): full-text by the standard
# analyzer, and filterable, so an exact lookup is a filter on the values beside them.
EXACT: dict[str, tuple[str, ...]] = {DOCUMENTS: (), KNOWLEDGE: ("aliases",)}
COPIES = {
    name: {key for field in texts.values() for key, _ in field[1:]} for name, texts in TEXTS.items()
}
_JAPANESE = re.compile(r"[぀-ヿㇰ-ㇿｦ-ﾟ]")
_HAN = re.compile(r"[一-鿿]")
_HANGUL = re.compile(r"[가-힣ᄀ-ᇿ㄰-㆏]")
_INDEX_NAME = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")


class FilterTooLarge(ValueError):
    """A filter comparing more values than the service takes: the caller says less."""


def index_name(name: str, project: str) -> str:
    """The service's index of `name` (documents-v1, knowledge-v1) for one project."""
    if name not in INDEXES:
        raise ValueError(f"No search index {name}")
    found = f"{name}-{project}".lower()
    if not _INDEX_NAME.match(found) or ".." in found:
        raise ValueError("A project id names an index of the service")
    return found


def japanese(text: str) -> bool:
    """Whether a text is written in Japanese: kana, or kanji with no Hangul."""
    return bool(_JAPANESE.search(text)) or (bool(_HAN.search(text)) and not _HANGUL.search(text))


def _validate_text_keys(keys: list[str], context: str) -> None:
    if len(keys) > MAX_TEXT_FIELDS or len(set(keys)) != len(keys):
        logging.getLogger(__name__).error(
            "s3vectors.invalid_text_keys context=%s count=%d", context, len(keys)
        )
        raise ValueError(f"{context} requires at most {MAX_TEXT_FIELDS} distinct metadata keys")


def configuration(name: str) -> dict[str, Any]:
    """The index's metadata configuration: its text fields kept out of filters (they are
    larger than a filterable value) and searched as words by their analyzers."""
    texts = [key for field in TEXTS[name].values() for key, _ in field]
    _validate_text_keys(texts, f"{name} non-filterable keys")
    _validate_text_keys([*texts, *EXACT[name]], f"{name} text search configurations")
    return {
        "nonFilterableMetadataKeys": texts,
        "textSearchConfigurations": [
            {"metadataKey": key, **({"language": language} if language else {})}
            for field in TEXTS[name].values()
            for key, language in field
        ]
        + [{"metadataKey": key} for key in EXACT[name]],
    }


def _text(value: Any) -> str:
    if isinstance(value, list):
        return " ".join(str(v) for v in value)
    return "" if value is None else str(value)


def metadata(name: str, fields: dict[str, Any]) -> dict[str, Any]:
    """A record's fields as the service keeps them: each text field with its copies."""
    out = {k: v for k, v in fields.items() if v is not None and v != []}
    for field, copies in TEXTS[name].items():
        if field in fields:
            text = _text(fields[field])
            for key, _ in copies:
                out[key] = text
    return out


def returned(name: str, found: dict[str, Any] | None) -> dict[str, Any]:
    """A hit's fields as the record was put: the copies dropped, whole numbers as ints."""
    return {
        k: int(v) if isinstance(v, float) and v.is_integer() else v
        for k, v in (found or {}).items()
        if k not in COPIES[name]
    }


def translated(expression: Filter) -> dict[str, Any]:
    """The filter in the service's metadata filter language. A Not is pushed down to its
    fields (De Morgan), and a record without the field passes it, as in the other
    indexes (search_index.holds)."""
    match expression:
        case Eq(field=field, value=value):
            return {field: {"$eq": value}}
        case In(field=field, values=values):
            return {field: {"$in": list(values)}}
        case All(parts=parts):
            return _joined("$and", [translated(p) for p in parts])
        case AnyOf(parts=parts):
            return _joined("$or", [translated(p) for p in parts])
        case Not(part=part):
            return _negated(part)
    raise TypeError("Not a filter")


def _negated(expression: Filter) -> dict[str, Any]:
    match expression:
        case Eq(field=field, value=value):
            return _or_missing(field, {"$ne": value})
        case In(field=field, values=values):
            return _or_missing(field, {"$nin": list(values)})
        case All(parts=parts):
            return _joined("$or", [_negated(p) for p in parts])
        case AnyOf(parts=parts):
            return _joined("$and", [_negated(p) for p in parts])
        case Not(part=part):
            return translated(part)
    raise TypeError("Not a filter")


def _or_missing(field: str, condition: dict[str, Any]) -> dict[str, Any]:
    return {"$or": [{field: {"$exists": False}}, {field: condition}]}


def _joined(op: str, parts: list[dict[str, Any]]) -> dict[str, Any]:
    if not parts:
        raise ValueError("An empty filter")
    return parts[0] if len(parts) == 1 else {op: parts}


def constraints(expression: Any) -> int:
    """How many constraints the service counts in a translated filter: one per value."""
    if isinstance(expression, dict):
        total = 0
        for key, value in expression.items():
            if key in ("$and", "$or"):
                total += sum(constraints(p) for p in value)
            elif key in ("$in", "$nin"):
                total += len(value)
            elif key.startswith("$"):
                total += 1
            else:
                total += constraints(value) if isinstance(value, dict) else 1
        return total
    return 1


def project_of(expression: Filter) -> str:
    """The project a search is held to: its filter's Eq("project_id", ...), at the top or
    among an All's parts. Every search names one; an index is a project's."""
    match expression:
        case Eq(field="project_id", value=value) if isinstance(value, str):
            return value
        case All(parts=parts):
            for part in parts:
                if isinstance(part, Eq) and part.field == "project_id":
                    return str(part.value)
    raise ValueError("A search is held to one project")


def project_of_key(key: str) -> str:
    project, sep, _ = key.partition("#")
    if not sep or not project:
        raise ValueError("A record's key starts with its project")
    return project


class _Service:
    def __init__(self, bucket: str, *, read_timeout: int) -> None:
        if not bucket:
            raise ValueError("The vector bucket is named")
        self.bucket = bucket
        self.client = boto3.client(
            "s3vectors",
            config=Config(
                connect_timeout=2,
                read_timeout=read_timeout,
                retries={"mode": "standard", "total_max_attempts": 3},
                max_pool_connections=32,
            ),
        )

    def call(self, operation: Callable[..., dict[str, Any]], **arguments: Any) -> dict[str, Any]:
        """`operation` (one of the client's, named where it is made: the AWS call list
        reads it there) on the install's bucket."""
        try:
            return operation(vectorBucketName=self.bucket, **arguments)
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code", "")
            if code in ("ValidationException", "ConflictException"):
                raise RuntimeError(f"The search was refused: {code}") from error
            if code == "NotFoundException":
                raise _Missing(code) from error
            raise SearchUnavailable(code or type(error).__name__) from error
        except BotoCoreError as error:
            raise SearchUnavailable(type(error).__name__) from error


class _Missing(RuntimeError):
    """The project's index is not made yet (nothing was written to it)."""


def _by_project(records: Iterable[SearchRecord]) -> dict[str, list[SearchRecord]]:
    grouped: dict[str, list[SearchRecord]] = defaultdict(list)
    for record in records:
        project = record.fields.get("project_id")
        if not isinstance(project, str) or project_of_key(record.key) != project:
            raise ValueError("A record is its project's, by its key and its field")
        grouped[project].append(record)
    return grouped


class S3VectorsPut:
    """Puts records, making the project's index the first time it is written."""

    def __init__(self, bucket: str) -> None:
        self.service = _Service(bucket, read_timeout=WRITE_TIMEOUT_S)
        self._made: set[str] = set()

    def __call__(self, name: str, records: list[SearchRecord]) -> None:
        if name not in INDEXES:
            raise ValueError(f"No search index {name}")
        for record in records:
            check_record(record, DIMENSION)
            if record.vector is None:
                raise ValueError("A record of this index has its vector")
        for project, held in _by_project(records).items():
            index = index_name(name, project)
            self._ensure(name, index)
            for at in range(0, len(held), PUT_BATCH):
                self.service.call(
                    self.service.client.put_vectors,
                    indexName=index,
                    vectors=[
                        {
                            "key": r.key,
                            "data": {"float32": [float(v) for v in r.vector or ()]},
                            "metadata": metadata(name, dict(r.fields)),
                        }
                        for r in held[at : at + PUT_BATCH]
                    ],
                )

    def _ensure(self, name: str, index: str) -> None:
        if index in self._made:
            return
        try:
            self.service.call(self.service.client.get_index, indexName=index)
        except _Missing:
            try:
                self.service.call(
                    self.service.client.create_index,
                    indexName=index,
                    dataType="float32",
                    dimension=DIMENSION,
                    distanceMetric="cosine",
                    metadataConfiguration=configuration(name),
                )
            except RuntimeError as error:
                # Another writer made it first: it is there now.
                if "ConflictException" not in str(error):
                    raise
        self._made.add(index)


class S3VectorsDelete:
    def __init__(self, bucket: str, *, interactive: bool = False) -> None:
        # The API deletes in a person's request; the worker in its own time.
        self.service = _Service(
            bucket, read_timeout=READ_TIMEOUT_S * 4 if interactive else WRITE_TIMEOUT_S
        )

    def __call__(self, name: str, keys: list[str]) -> None:
        if name not in INDEXES:
            raise ValueError(f"No search index {name}")
        grouped: dict[str, list[str]] = defaultdict(list)
        for key in keys:
            grouped[project_of_key(key)].append(key)
        for project, held in grouped.items():
            for at in range(0, len(held), PUT_BATCH):
                try:
                    self.service.call(
                        self.service.client.delete_vectors,
                        indexName=index_name(name, project),
                        keys=held[at : at + PUT_BATCH],
                    )
                except _Missing:
                    break  # nothing was written to it: nothing to delete


class S3VectorsVisible:
    """Whether every key is held now, with fields the filter passes."""

    def __init__(self, bucket: str) -> None:
        self.service = _Service(bucket, read_timeout=READ_TIMEOUT_S)

    def __call__(self, name: str, keys: list[str], expression: Filter) -> bool:
        if not keys:
            return True
        index = index_name(name, project_of(expression))
        held: dict[str, dict[str, Any]] = {}
        for at in range(0, len(keys), GET_BATCH):
            try:
                answer = self.service.call(
                    self.service.client.get_vectors,
                    indexName=index,
                    keys=keys[at : at + GET_BATCH],
                    returnData=False,
                    returnMetadata=True,
                )
            except _Missing:
                return False
            held |= {v["key"]: returned(name, v.get("metadata")) for v in answer["vectors"]}
        return all(k in held and holds(expression, held[k]) for k in keys)


class S3VectorsQuery:
    """Words, exact values and meaning, three orders under the same filter, asked at once."""

    def __init__(self, bucket: str) -> None:
        self.service = _Service(bucket, read_timeout=READ_TIMEOUT_S)

    def __call__(self, name: str, query: SearchQuery) -> SearchResult:
        if name not in INDEXES:
            raise ValueError(f"No search index {name}")
        check_query(query, DIMENSION)
        index = index_name(name, project_of(query.filter))
        scope = translated(query.filter)
        if constraints(scope) > SERVICE_CONSTRAINTS:
            raise FilterTooLarge("The filter compares more values than the service takes")
        asked: dict[str, dict[str, Any]] = {}
        texts = self._texts(name, query)
        if texts:
            asked["words"] = {"queryTexts": texts, "returnScores": True, "filter": scope}
        if query.exact:
            _validate_text_keys(list(query.exact_fields), f"{name} exact query")
            exact = translated(All((query.filter, AnyOf(tuple(
                In(f, tuple(query.exact)) for f in query.exact_fields
            )))))  # fmt: skip
            if constraints(exact) > SERVICE_CONSTRAINTS:
                raise FilterTooLarge("The filter compares more values than the service takes")
            asked["exact"] = {
                "queryTexts": [
                    {"text": " ".join(query.exact)[:MAX_QUERY_TEXT], "metadataKey": f}
                    for f in query.exact_fields
                ],
                "returnScores": True,
                "filter": exact,
            }
        if query.vector is not None:
            asked["meaning"] = {
                "queryVector": {"float32": [float(v) for v in query.vector]},
                "returnDistance": True,
                "filter": scope,
            }
        if not asked:
            return SearchResult()
        with ThreadPoolExecutor(max_workers=len(asked)) as pool:
            futures = {
                kind: pool.submit(self._ranked, name, index, kind, arguments, query.size)
                for kind, arguments in asked.items()
            }
            found = {kind: future.result() for kind, future in futures.items()}
        return SearchResult(
            words=found.get("words", []),
            meaning=found.get("meaning", []),
            exact=found.get("exact", []),
        )

    @staticmethod
    def _texts(name: str, query: SearchQuery) -> list[dict[str, str]]:
        if not query.text.strip():
            return []
        text = query.text[:MAX_QUERY_TEXT]
        written_in_japanese = japanese(text)
        texts = []
        for field in query.text_fields:
            copies = TEXTS[name].get(field)
            if copies is None:
                raise ValueError(f"No text field {field} in {name}")
            texts += [
                {"text": text, "metadataKey": key}
                for key, language in copies
                if language != "ja" or written_in_japanese
            ]
        _validate_text_keys([item["metadataKey"] for item in texts], f"{name} query")
        return texts

    def _ranked(
        self, name: str, index: str, kind: str, arguments: dict[str, Any], size: int
    ) -> list[SearchHit]:
        hits: list[SearchHit] = []
        token = ""
        while len(hits) < size:
            try:
                answer = self.service.call(
                    self.service.client.query_vectors,
                    indexName=index,
                    topK=size,
                    returnMetadata=True,
                    **arguments,
                    **({"nextToken": token} if token else {}),
                )
            except _Missing:
                return []  # nothing written to the project's index yet: no hits
            hits += [self._hit(name, kind, v) for v in answer.get("vectors", [])]
            token = answer.get("nextToken") or ""
            if not token:
                break
        return hits[:size]

    @staticmethod
    def _hit(name: str, kind: str, found: dict[str, Any]) -> SearchHit:
        if kind == "meaning":
            score = 1.0 - float(found.get("distance", 1.0))
        else:
            scores = found.get("scores") or {}
            score = sum(float(s.get("score", 0.0)) for s in scores.get("bm25Scores") or [])
        return SearchHit(str(found["key"]), score, returned(name, found.get("metadata")))
