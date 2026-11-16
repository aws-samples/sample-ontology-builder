"""The search index on OpenSearch Serverless (one NextGen vector collection, Knoria-Data's
SearchCollection): each capability of application.search.search_index.SearchIndex a class
of its own, so each role runs, and is granted, only what it does (docs/aws-calls.txt).

Requests are signed with SigV4 for the service `aoss` by botocore (the SDK every adapter
already carries; the collection's data API is plain HTTPS). An index is created with its
mapping the first time a writer meets it (the worker); a reader that meets a missing index
gets no hits, never an error that reads as "nothing found" for one that reads as "down".

Words are searched with every text field's analyzers at once (standard, nori for Korean,
kuromoji for Japanese): a document or a label is of one of three languages and the field
does not say which. Meaning is searched with k-NN under the same filter. Neither result is
scored against the other here: core.search.fusion ranks them together.
"""

import hashlib
import json
import logging
import random
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import quote, urlsplit

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.httpsession import URLLib3Session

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
)

log = logging.getLogger(__name__)

# Who runs each call made here (packages/adapters/tests/test_aws_calls.py, aws-calls.txt).
RUNS_AS = {
    "SearchPut": ("worker",),
    "SearchDelete": ("worker", "api"),
    "SearchVisible": ("worker",),
    # The answerer: agent chat's search_documents through its in-process MCP backend; the
    # worker: a registered evaluation's agent and the question workers' knowledge search.
    "SearchQueryCall": ("api", "mcp", "answerer", "worker"),
}
DIMENSION = 1024
# Records per _bulk request: a document chunk is about 10 KB with its vector.
BATCH = 100
# A search runs inside a person's request: a slow answer is retried once, then it fails.
READ_TIMEOUT_S = 4
WRITE_TIMEOUT_S = 30
ATTEMPTS = 3
_TEXT = {
    "type": "text",
    "analyzer": "standard",
    "fields": {
        "ko": {"type": "text", "analyzer": "nori"},
        "ja": {"type": "text", "analyzer": "kuromoji"},
    },
}
_VECTOR = {"type": "knn_vector", "dimension": DIMENSION, "space_type": "cosinesimil"}
_KEYWORD = {"type": "keyword"}
_INT = {"type": "integer"}
MAPPINGS: dict[str, dict[str, Any]] = {
    DOCUMENTS: {
        "project_id": _KEYWORD,
        "document_id": _KEYWORD,
        # "{document_id}#{analysis_version}": one terms clause filters many documents at
        # their versions (a version's chunks are never found once another is current).
        "document_version": _KEYWORD,
        "analysis_version": _INT,
        "collection_id": _KEYWORD,
        "segment": _INT,
        "start": _INT,
        "end": _INT,
        "source_sha256": _KEYWORD,
        "text": _TEXT,
        "context": _TEXT,
        "embedding": _VECTOR,
    },
    KNOWLEDGE: {
        "project_id": _KEYWORD,
        "kind": _KEYWORD,
        "item_id": _KEYWORD,
        "text_sha": _KEYWORD,
        "meaning_id": _KEYWORD,
        # Every table and column the item needs: it is shown to a person only when they may
        # read all of them (a filter refuses any one denied, never "any one allowed").
        "required_tables": _KEYWORD,
        "required_columns": _KEYWORD,
        "services": _KEYWORD,
        # Its names normalised (knowledge/aliases.py): exact lookups, no analyzer.
        "aliases": _KEYWORD,
        "labels": _TEXT,
        "text": _TEXT,
        "embedding": _VECTOR,
    },
}


class SearchUnavailable(RuntimeError):
    """The collection did not answer (throttled, failing, unreachable): never "no hits"."""


def endpoint_region(host: str) -> str:
    """The region of a collection's endpoint: <id>.<region>.aoss.amazonaws.com, or
    <id>.aoss.<region>.on.aws as a NextGen collection's is (CloudFormation's
    CollectionEndpoint, measured 2026-11-17)."""
    parts = host.split(".")
    if len(parts) == 5 and parts[1] == "aoss" and parts[3:] == ["on", "aws"]:
        region = parts[2]
    elif len(parts) == 5 and parts[2] == "aoss" and parts[3:] == ["amazonaws", "com"]:
        region = parts[1]
    else:
        raise ValueError("Not an OpenSearch Serverless collection endpoint")
    if not parts[0] or not region:
        raise ValueError("Not an OpenSearch Serverless collection endpoint")
    return region


class _Collection:
    def __init__(self, endpoint: str, *, read_timeout: int) -> None:
        parsed = urlsplit(endpoint)
        if parsed.scheme != "https" or not parsed.hostname or parsed.path not in {"", "/"}:
            raise ValueError("The search endpoint is a collection's HTTPS origin")
        self.region = endpoint_region(parsed.hostname)
        self.origin = f"https://{parsed.hostname}"
        self.credentials = boto3.Session().get_credentials()
        if self.credentials is None:
            raise RuntimeError("No AWS credentials for the search collection")
        self.http = URLLib3Session(timeout=read_timeout, max_pool_connections=16)
        self._ready: set[str] = set()

    def request(
        self, method: str, path: str, body: Any = None, *, ndjson: bool = False
    ) -> tuple[int, Any]:
        if body is None:
            data = b""
        elif ndjson:
            data = (
                "\n".join(json.dumps(line, ensure_ascii=False) for line in body) + "\n"
            ).encode()
        else:
            data = json.dumps(body, ensure_ascii=False).encode()
        headers = {
            "Content-Type": "application/x-ndjson" if ndjson else "application/json",
            # The service requires the payload's hash as a header of its own.
            "x-amz-content-sha256": hashlib.sha256(data).hexdigest(),
        }
        for attempt in range(ATTEMPTS):
            request = AWSRequest(method=method, url=self.origin + path, data=data, headers=headers)
            SigV4Auth(self.credentials.get_frozen_credentials(), "aoss", self.region).add_auth(
                request
            )
            try:
                response = self.http.send(request.prepare())
            except Exception as error:  # a connection that failed is the service unreachable
                if attempt == ATTEMPTS - 1:
                    raise SearchUnavailable(type(error).__name__) from error
            else:
                status = response.status_code
                if status not in {429, 500, 502, 503, 504}:
                    text = response.content.decode() if response.content else ""
                    return status, json.loads(text) if text else None
                if attempt == ATTEMPTS - 1:
                    raise SearchUnavailable(f"status {status}")
            time.sleep(0.2 * 2**attempt + random.random() * 0.1)
        raise SearchUnavailable("no attempt answered")

    def ensure(self, name: str) -> None:
        """The index exists with its mapping (the writer's first call makes it)."""
        if name in self._ready:
            return
        if name not in MAPPINGS:
            raise ValueError(f"No search index {name}")
        status, _ = self.request("HEAD", f"/{quote(name)}")
        if status == 404:
            status, body = self.request(
                "PUT",
                f"/{quote(name)}",
                {"settings": {"index": {"knn": True}}, "mappings": {"properties": MAPPINGS[name]}},
            )
            # Two writers meeting the same new index: the second finds it made.
            exists = "resource_already_exists_exception" in json.dumps(body or {})
            if status >= 300 and not exists:
                raise RuntimeError(f"The search index {name} was not created: {status} {body}")
        elif status >= 300:
            raise RuntimeError(f"The search index {name} could not be read: {status}")
        self._ready.add(name)


def translate(expression: Filter) -> dict[str, Any]:
    """The filter as an OpenSearch query clause."""
    match expression:
        case Eq(field=name, value=value):
            return {"term": {name: value}}
        case In(field=name, values=values):
            return {"terms": {name: list(values)}}
        case All(parts=parts):
            return {"bool": {"filter": [translate(p) for p in parts]}}
        case AnyOf(parts=parts):
            return {"bool": {"should": [translate(p) for p in parts], "minimum_should_match": 1}}
        case Not(part=part):
            return {"bool": {"must_not": [translate(part)]}}
    raise TypeError("Not a filter")


def _hits(body: Any) -> list[SearchHit]:
    found = (body or {}).get("hits", {}).get("hits", [])
    return [
        SearchHit(str(h["_id"]), float(h.get("_score") or 0.0), dict(h.get("_source") or {}))
        for h in found
    ]


def _searched(fields: tuple[str, ...]) -> list[str]:
    # Each text field with its language subfields: one match finds a word in any of them.
    return [f"{f}{suffix}" for f in fields for suffix in ("", ".ko", ".ja")]


class SearchPut:
    def __init__(self, endpoint: str) -> None:
        self.collection = _Collection(endpoint, read_timeout=WRITE_TIMEOUT_S)

    def __call__(self, name: str, records: list[SearchRecord]) -> None:
        self.collection.ensure(name)
        for record in records:
            check_record(record, DIMENSION)
        for at in range(0, len(records), BATCH):
            lines: list[Any] = []
            for record in records[at : at + BATCH]:
                source = dict(record.fields)
                if record.vector is not None:
                    source["embedding"] = list(record.vector)
                lines += [{"index": {"_index": name, "_id": record.key}}, source]
            status, body = self.collection.request("POST", "/_bulk", lines, ndjson=True)
            if status >= 300 or (body or {}).get("errors"):
                failed = [
                    item.get("index", {}).get("error")
                    for item in (body or {}).get("items", [])
                    if item.get("index", {}).get("error")
                ]
                raise RuntimeError(f"Search records were not written: {status} {failed[:3]}")


class SearchDelete:
    def __init__(self, endpoint: str, *, interactive: bool = False) -> None:
        # The API deletes in a person's request; the worker in its own time.
        self.collection = _Collection(
            endpoint, read_timeout=READ_TIMEOUT_S if interactive else WRITE_TIMEOUT_S
        )

    def __call__(self, name: str, keys: list[str]) -> None:
        if name not in INDEXES:
            raise ValueError(f"No search index {name}")
        for at in range(0, len(keys), BATCH):
            lines = [{"delete": {"_index": name, "_id": key}} for key in keys[at : at + BATCH]]
            status, body = self.collection.request("POST", "/_bulk", lines, ndjson=True)
            if status == 404:
                return  # no index yet: nothing was ever written to delete
            # A key that is not there is no error: deleting again is free.
            errors = [
                item["delete"]
                for item in (body or {}).get("items", [])
                if item.get("delete", {}).get("status") not in {200, 404}
            ]
            if status >= 300 or errors:
                raise RuntimeError(f"Search records were not deleted: {status} {errors[:3]}")


class SearchQueryCall:
    """Words, exact values and meaning, each its own request under the same filter, at once."""

    def __init__(self, endpoint: str) -> None:
        self.collection = _Collection(endpoint, read_timeout=READ_TIMEOUT_S)

    def _search(self, name: str, body: dict[str, Any]) -> list[SearchHit]:
        status, answer = self.collection.request("POST", f"/{quote(name)}/_search", body)
        if status == 404:
            return []  # the index is made by its first write: nothing indexed yet
        if status >= 300:
            raise RuntimeError(f"The search was refused: {status} {str(answer)[:300]}")
        return _hits(answer)

    def __call__(self, name: str, query: SearchQuery) -> SearchResult:
        if name not in INDEXES:
            raise ValueError(f"No search index {name}")
        check_query(query, DIMENSION)
        where = translate(query.filter)
        hidden = {"excludes": ["embedding"]}
        asked: dict[str, dict[str, Any]] = {}
        if query.text:
            asked["words"] = {
                "size": query.size,
                "_source": hidden,
                "query": {
                    "bool": {
                        "filter": [where],
                        "must": [
                            {
                                "multi_match": {
                                    "query": query.text,
                                    "fields": _searched(query.text_fields),
                                    "type": "most_fields",
                                }
                            }
                        ],
                    }
                },
            }
        if query.exact:
            asked["exact"] = {
                "size": query.size,
                "_source": hidden,
                "query": {
                    "bool": {
                        "filter": [
                            where,
                            {
                                "bool": {
                                    "should": [
                                        {"terms": {f: list(query.exact)}}
                                        for f in query.exact_fields
                                    ],
                                    "minimum_should_match": 1,
                                }
                            },
                        ]
                    }
                },
                "sort": ["_doc"],
            }
        if query.vector is not None:
            asked["meaning"] = {
                "size": query.size,
                "_source": hidden,
                "query": {
                    "knn": {
                        "embedding": {
                            "vector": list(query.vector),
                            "k": query.size,
                            "filter": where,
                        }
                    }
                },
            }
        with ThreadPoolExecutor(max_workers=3) as pool:
            done = dict(
                zip(
                    asked,
                    pool.map(lambda body: self._search(name, body), asked.values()),
                    strict=True,
                )
            )
        return SearchResult(
            words=done.get("words", []),
            meaning=done.get("meaning", []),
            exact=done.get("exact", []),
        )


class SearchVisible:
    """Whether a search finds every key now (the index's refresh, not a fixed wait)."""

    def __init__(self, endpoint: str) -> None:
        self.collection = _Collection(endpoint, read_timeout=READ_TIMEOUT_S)

    def __call__(self, name: str, keys: list[str], expression: Filter) -> bool:
        if not keys:
            return True
        status, body = self.collection.request(
            "POST",
            f"/{quote(name)}/_search",
            {
                "size": len(keys),
                "_source": False,
                "query": {"bool": {"filter": [translate(expression), {"ids": {"values": keys}}]}},
            },
        )
        if status == 404:
            return False
        if status >= 300:
            raise RuntimeError(f"The search was refused: {status}")
        return {h.key for h in _hits(body)} >= set(keys)
