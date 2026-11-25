"""Neptune's SPARQL endpoint, signed with the caller's role (IAM authentication).

Only functions inside the graph VPC reach it: the loader, the graph's one writer, and
the reader, which only reads.
"""

import http.client
import json
import re
import ssl
import time
import urllib.parse
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

from core.query.execution_trace import fingerprint, span


@contextmanager
def _timed(metrics: dict[str, float], key: str) -> Iterator[None]:
    started = time.monotonic()
    try:
        yield
    finally:
        metrics[key] = round((time.monotonic() - started) * 1000, 3)


def _timed_opener(metrics: dict[str, float]) -> urllib.request.OpenerDirector:
    """Measure DNS/TCP/TLS separately while retaining urllib's HTTPS/proxy/error handling."""

    class Connection(http.client.HTTPSConnection):
        def connect(self) -> None:
            with span("graph.connect"), _timed(metrics, "connect_ms"):
                super().connect()

        def getresponse(self) -> http.client.HTTPResponse:
            # Includes server work and network wait, not a database-only execution time.
            with span("graph.response_wait"), _timed(metrics, "response_wait_ms"):
                return super().getresponse()

    class Handler(urllib.request.HTTPSHandler):
        _context: ssl.SSLContext

        def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
            return self.do_open(Connection, req, context=self._context)

    return urllib.request.build_opener(Handler())


def _post(
    endpoint: str,
    form: dict[str, str],
    timeout: int,
    timings: dict[str, float] | None = None,
) -> bytes:
    url = f"https://{endpoint}:8182/sparql"
    body = urllib.parse.urlencode(form).encode()
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if "query" in form:
        headers["Accept"] = "application/sparql-results+json"
    request = AWSRequest(method="POST", url=url, data=body, headers=headers)
    metrics = timings if timings is not None else {}
    with span("graph.sign"), _timed(metrics, "sign_ms"):
        session = boto3.Session()
        SigV4Auth(session.get_credentials(), "neptune-db", session.region_name).add_auth(request)
    prepared = urllib.request.Request(url, data=body, headers=dict(request.headers), method="POST")
    open_request = _timed_opener(metrics).open if timings is not None else urllib.request.urlopen
    with (
        span(
            "graph.request",
            operation="select" if "query" in form else "update",
            statement_hash=fingerprint(form),
            request_bytes=len(body),
        ),
        _timed(metrics, "request_ms"),
        open_request(prepared, timeout=timeout) as response,
        span("graph.body_read"),
        _timed(metrics, "body_read_ms"),
    ):
        read: bytes = response.read()
    return read


def update(endpoint: str, sparql: str) -> None:
    _post(endpoint, {"update": sparql}, timeout=120)


class GraphResponseCut(RuntimeError):
    """A SELECT's answer that is not whole: the server stopped streaming it (its query
    timed out, or another error ended it after the first rows were sent). Said as such,
    with what the server wrote last, never as the JSON it leaves unfinished."""


# What Neptune writes in the stream when it stops a query after rows were sent.
_STOPPED = re.compile(rb'"(?:code|detailedMessage)"\s*:\s*"([^"]{1,200})"')


def select(
    endpoint: str,
    sparql: str,
    timeout: int = 20,
    *,
    timings: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """The rows of a SELECT, as SPARQL JSON bindings. An answer cut short raises
    GraphResponseCut: rows read from it would be a part said as the whole."""
    body = _post(endpoint, {"query": sparql}, timeout, timings)
    try:
        rows: list[dict[str, Any]] = json.loads(body)["results"]["bindings"]
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        said = [m.decode(errors="replace") for m in _STOPPED.findall(body[-4096:])]
        raise GraphResponseCut(
            f"graph answer cut after {len(body)} bytes" + (f": {'; '.join(said)}" if said else "")
        ) from error
    return rows
