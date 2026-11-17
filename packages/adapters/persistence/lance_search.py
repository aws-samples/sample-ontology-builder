"""The search index on LanceDB: the search service Lambda (packages/search_service, Rust)
on an S3 Express One Zone directory bucket, invoked for each capability of
application.search.search_index.SearchIndex, as the OpenSearch adapter does it over HTTPS
(search_index.py). Either is the install's, chosen once (search_backends.py).

The service cuts every text into words itself (Korean, Japanese and English in one
text: Lindera and ICU), keeps one table per index and project, and answers words,
meaning and exact values as three orders under one filter; core.search.fusion ranks
them together here, as for OpenSearch. The filter is sent as its structure, never as
SQL: the service checks every field against the index's columns and quotes every value.
"""

import json
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from adapters.persistence.search_index import DIMENSION, SearchUnavailable
from application.search.search_index import (
    INDEXES,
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

# Who runs each call made here (packages/adapters/tests/test_aws_calls.py, aws-calls.txt).
RUNS_AS = {
    # The one invocation every capability makes (lambda:InvokeFunction on the service):
    # the worker writes; the API deletes a person's document; all search.
    "_Service": ("api", "mcp", "answerer", "worker"),
}
# Records a request carries: one is about 20 KB as JSON with its vector, under the 6 MB
# a synchronous invocation takes.
BATCH = 50
READ_TIMEOUT_S = 5
WRITE_TIMEOUT_S = 120


def wire(expression: Filter) -> dict[str, Any]:
    """The filter as the service reads it: its structure, by operator."""
    match expression:
        case Eq(field=name, value=value):
            return {"op": "eq", "field": name, "value": value}
        case In(field=name, values=values):
            return {"op": "in", "field": name, "values": list(values)}
        case All(parts=parts):
            return {"op": "all", "parts": [wire(p) for p in parts]}
        case AnyOf(parts=parts):
            return {"op": "any", "parts": [wire(p) for p in parts]}
        case Not(part=part):
            return {"op": "not", "part": wire(part)}
    raise TypeError("Not a filter")


class _Service:
    def __init__(self, function_name: str, *, read_timeout: int) -> None:
        if not function_name:
            raise ValueError("The search service's function is named")
        self.function_name = function_name
        self.client = boto3.client(
            "lambda",
            config=Config(
                connect_timeout=2,
                read_timeout=read_timeout,
                retries={"mode": "standard", "total_max_attempts": 2},
                max_pool_connections=16,
            ),
        )

    def call(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self.client.invoke(
                FunctionName=self.function_name, Payload=json.dumps(payload).encode()
            )
            body: Any = json.loads(response["Payload"].read() or b"null")
        except (BotoCoreError, ClientError) as error:
            raise SearchUnavailable(type(error).__name__) from error
        if response.get("FunctionError"):
            # The store failed (a commit lost to another writer, a read that timed out):
            # said as the service down, never as no hits.
            raise SearchUnavailable(str((body or {}).get("errorMessage", "failed"))[:200])
        if not isinstance(body, dict):
            raise SearchUnavailable("no answer")
        if body.get("refused"):
            raise RuntimeError(f"The search was refused: {body.get('error')}")
        return body


def _hits(found: Any) -> list[SearchHit]:
    return [
        SearchHit(str(h["key"]), float(h.get("score") or 0.0), dict(h.get("fields") or {}))
        for h in found or []
    ]


class LancePut:
    def __init__(self, function_name: str) -> None:
        self.service = _Service(function_name, read_timeout=WRITE_TIMEOUT_S)

    def __call__(self, name: str, records: list[SearchRecord]) -> None:
        if name not in INDEXES:
            raise ValueError(f"No search index {name}")
        for record in records:
            check_record(record, DIMENSION)
        for at in range(0, len(records), BATCH):
            self.service.call(
                {
                    "call": "put",
                    "index": name,
                    "records": [
                        {
                            "key": r.key,
                            "fields": dict(r.fields),
                            "vector": list(r.vector) if r.vector is not None else None,
                        }
                        for r in records[at : at + BATCH]
                    ],
                }
            )


class LanceDelete:
    def __init__(self, function_name: str, *, interactive: bool = False) -> None:
        # The API deletes in a person's request; the worker in its own time.
        self.service = _Service(
            function_name, read_timeout=READ_TIMEOUT_S * 4 if interactive else WRITE_TIMEOUT_S
        )

    def __call__(self, name: str, keys: list[str]) -> None:
        if name not in INDEXES:
            raise ValueError(f"No search index {name}")
        for at in range(0, len(keys), 500):
            self.service.call({"call": "delete", "index": name, "keys": keys[at : at + 500]})


class LanceVisible:
    def __init__(self, function_name: str) -> None:
        self.service = _Service(function_name, read_timeout=READ_TIMEOUT_S)

    def __call__(self, name: str, keys: list[str], expression: Filter) -> bool:
        if not keys:
            return True
        answer = self.service.call(
            {"call": "visible", "index": name, "keys": keys, "filter": wire(expression)}
        )
        return bool(answer.get("visible"))


class LanceQueryCall:
    """Words, exact values and meaning, three orders under the same filter, at once."""

    def __init__(self, function_name: str) -> None:
        self.service = _Service(function_name, read_timeout=READ_TIMEOUT_S)

    def __call__(self, name: str, query: SearchQuery) -> SearchResult:
        if name not in INDEXES:
            raise ValueError(f"No search index {name}")
        check_query(query, DIMENSION)
        answer = self.service.call(
            {
                "call": "search",
                "index": name,
                "query": {
                    "filter": wire(query.filter),
                    # Every text field is searched (the service keeps one keyword column).
                    "text": query.text,
                    "exact": list(query.exact),
                    "exact_fields": list(query.exact_fields),
                    "vector": list(query.vector) if query.vector is not None else None,
                    "size": query.size,
                },
            }
        )
        return SearchResult(
            words=_hits(answer.get("words")),
            meaning=_hits(answer.get("meaning")),
            exact=_hits(answer.get("exact")),
        )


class LanceRetokenize:
    """A project's records given their keywords again from their own text (the service's
    tokenizer changed), their vectors as they are: an operator's (knoria_ops)."""

    def __init__(self, function_name: str) -> None:
        self.service = _Service(function_name, read_timeout=WRITE_TIMEOUT_S * 7)

    def __call__(self, name: str, project_id: str) -> int:
        if name not in INDEXES:
            raise ValueError(f"No search index {name}")
        answer = self.service.call({"call": "retokenize", "index": name, "project": project_id})
        return int(answer.get("retokenized") or 0)
