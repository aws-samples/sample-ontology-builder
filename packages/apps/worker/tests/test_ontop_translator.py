"""The translator Lambda: Ontop's SQL, and beside it the head of its reformulation (the
answer variables, the CONSTRUCT over the native columns, the NATIVE node), Ontop's own
mapping of the SQL's columns to the SPARQL's variables."""

import io
import json
import logging
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest

from adapters.execution.logs import JsonLines
from knoria_worker import ontop_translator

HEAD = "ans1(t, n)\nCONSTRUCT [t, n] [t/RDF(t1,xsd:string)]\n   NATIVE [t1, n]"
SQL = 'SELECT r1."t" AS "t1", COUNT(*) AS "n" FROM "dw"."users" r1 GROUP BY r1."t"'


def test_the_sql_comes_back_with_the_head_that_maps_its_columns(monkeypatch):
    monkeypatch.setenv("KNORIA_ONTOP_URL", "http://ontop")
    monkeypatch.setattr(
        ontop_translator,
        "urlopen",
        lambda request, timeout: io.BytesIO(f"{HEAD}\n{SQL}\n".encode()),
    )
    got = ontop_translator.handler({"sparql": "SELECT ...", "project_id": "p"}, None)
    assert got == {"sql": SQL, "head": HEAD}


def test_ontop_is_given_the_time_its_caller_says_else_fifty_seconds(monkeypatch):
    """A translation within the caller's time (lambda_translator)."""
    monkeypatch.setenv("KNORIA_ONTOP_URL", "http://ontop")
    given: list[float] = []

    def opened(request, timeout):
        given.append(timeout)
        assert parse_qs(request.data.decode())["timeout_s"] == [str(timeout)]
        return io.BytesIO(f"{HEAD}\n{SQL}\n".encode())

    monkeypatch.setattr(ontop_translator, "urlopen", opened)
    ontop_translator.handler({"sparql": "S", "project_id": "p", "timeout_s": 12}, None)
    ontop_translator.handler({"sparql": "S", "project_id": "p"}, None)
    assert given == [12.0, 50.0]


def ready(**changes):
    return {"ready": True, "project_id": "p", "version": 7, "reused": False, **changes}


def preparing(**changes):
    return {"action": "prepare", "project_id": "p", "version": 7, **changes}


class Context:
    def __init__(self, *remaining):
        self.remaining = iter(remaining)

    def get_remaining_time_in_millis(self):
        return next(self.remaining)


def router(monkeypatch, body=None, *, status=200, connect_error=None):
    """A preparation transport with separately observable connect and read budgets."""
    monkeypatch.setenv("KNORIA_ONTOP_URL", "http://ontop.internal:8080")
    opened = []

    class Connection:
        def __init__(self, host, port, timeout):
            self.host, self.port, self.connect_timeout = host, port, timeout
            self.sock = SimpleNamespace(settimeout=self.read_timeout)
            self.requests = []
            self.closed = False
            self.body_read = False
            opened.append(self)

        def read_timeout(self, timeout):
            self.timeout = timeout

        def connect(self):
            if connect_error:
                raise connect_error

        def request(self, method, path, body, headers):
            self.requests.append((method, path, parse_qs(body), headers))

        def getresponse(self):
            def read(limit):
                self.body_read = True
                value = ready() if body is None else body
                raw = value if isinstance(value, bytes) else json.dumps(value).encode()
                return raw[:limit]

            return SimpleNamespace(status=status, read=read)

        def close(self):
            self.closed = True

    monkeypatch.setattr(ontop_translator, "HTTPConnection", Connection)
    return opened


@pytest.mark.parametrize("reused", [False, True])
def test_prepare_pins_one_mapping_and_returns_only_versioned_readiness(monkeypatch, reused):
    opened = router(monkeypatch, ready(reused=reused, sql="private mapping text"))
    got = ontop_translator.handler(preparing(), None)
    assert got == {**ready(reused=reused), "protocol": 1}
    [connection] = opened
    assert (connection.host, connection.port) == ("ontop.internal", 8080)
    assert connection.connect_timeout == 3 and connection.timeout == 85
    [(method, path, form, headers)] = connection.requests
    assert (method, path) == ("POST", "/ontop/prepare")
    assert form == {"project": ["p"], "version": ["7"], "timeout_s": ["85.0"]}
    assert headers["Content-Type"].startswith("application/x-www-form-urlencoded")
    assert connection.closed


@pytest.mark.parametrize(
    "body",
    [
        ready(ready="true"),
        ready(project_id="another"),
        ready(version=8),
        ready(version=True),
        ready(version=7.0),
        ready(reused=0),
        ready(protocol=2),
        ready(protocol=True),
        [],
        b"not json",
        b"x" * (ontop_translator.PREPARE_RESPONSE_BYTES + 1),
    ],
)
def test_prepare_rejects_unmatched_or_malformed_readiness(monkeypatch, body):
    opened = router(monkeypatch, body)
    got = ontop_translator.handler(preparing(), None)
    assert got["ready"] is False and got["code"] == "ontop.prepare_invalid_response"
    assert opened[0].closed


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (404, "ontop.prepare_unavailable"),
        (502, "ontop.prepare_unavailable"),
        (503, "ontop.prepare_busy"),
        (504, "ontop.prepare_timeout"),
    ],
)
def test_prepare_never_returns_the_routers_private_error_body(monkeypatch, status, code):
    opened = router(monkeypatch, b"private mapping SQL", status=status)
    got = ontop_translator.handler(preparing(), None)
    assert got == {"ready": False, "error": code, "code": code, "protocol": 1}
    assert opened[0].closed and not opened[0].body_read


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (TimeoutError("private endpoint"), "ontop.prepare_timeout"),
        (ConnectionRefusedError("private endpoint"), "ontop.prepare_unavailable"),
    ],
)
def test_prepare_connect_failure_is_bounded_and_contains_no_exception_text(
    monkeypatch, error, code
):
    opened = router(monkeypatch, connect_error=error)
    got = ontop_translator.handler(preparing(), None)
    assert got["code"] == code and "private" not in json.dumps(got)
    assert opened[0].closed and not opened[0].requests


@pytest.mark.parametrize("version", [None, 0, -1, True, 7.0, "7"])
def test_prepare_never_substitutes_the_active_version(monkeypatch, version):
    opened = router(monkeypatch)
    got = ontop_translator.handler(preparing(version=version), None)
    assert got["code"] == "ontop.prepare_invalid_request"
    assert not opened


@pytest.mark.parametrize(
    "timeout",
    [None, True, "12", 0, -1, float("nan"), float("inf"), 10**1000],
)
@pytest.mark.parametrize("prepare", [False, True])
def test_invalid_timeouts_never_start_a_request(monkeypatch, timeout, prepare):
    opened = router(monkeypatch)
    monkeypatch.setattr(
        ontop_translator, "urlopen", lambda *_args, **_kwargs: pytest.fail("no HTTP request")
    )
    event = (
        preparing(timeout_s=timeout)
        if prepare
        else {"project_id": "p", "sparql": "S", "timeout_s": timeout}
    )
    got = ontop_translator.handler(event, None)
    assert "error" in got and not opened


def test_translation_and_preparation_have_distinct_caps(monkeypatch):
    opened = router(monkeypatch)
    monkeypatch.setattr(
        ontop_translator,
        "urlopen",
        lambda request, timeout: io.BytesIO(f"{HEAD}\n{SQL}\n".encode()),
    )
    for timeout in (1, 55):
        assert ontop_translator.handler(
            {"project_id": "p", "sparql": "S", "timeout_s": timeout}, None
        ) == {"sql": SQL, "head": HEAD}
    assert "error" in ontop_translator.handler(
        {"project_id": "p", "sparql": "S", "timeout_s": 56}, None
    )
    assert ontop_translator.handler(preparing(timeout_s=90), None)["ready"] is True
    assert opened[-1].timeout == 90
    assert ontop_translator.handler(preparing(timeout_s=91), None)["ready"] is False


def test_context_budget_is_rechecked_after_prepare_connect(monkeypatch):
    opened = router(monkeypatch)
    got = ontop_translator.handler(preparing(), Context(20_000, 12_000))
    assert got["ready"] is True
    [connection] = opened
    assert connection.connect_timeout == 3 and connection.timeout == 10
    assert connection.requests[0][2]["timeout_s"] == ["10.0"]


def test_no_prepare_is_sent_when_connect_used_the_remaining_context_budget(monkeypatch):
    opened = router(monkeypatch)
    got = ontop_translator.handler(preparing(), Context(20_000, 2_000))
    assert got["code"] == "ontop.prepare_timeout"
    assert opened[0].closed and not opened[0].requests


def test_translation_sends_its_reduced_context_budget_to_the_router(monkeypatch):
    monkeypatch.setenv("KNORIA_ONTOP_URL", "http://ontop")
    received = []

    def opened(request, timeout):
        received.append((timeout, parse_qs(request.data.decode())))
        return io.BytesIO(f"{HEAD}\n{SQL}\n".encode())

    monkeypatch.setattr(ontop_translator, "urlopen", opened)
    assert ontop_translator.handler(
        {"project_id": "p", "version": 7, "sparql": "S"}, Context(14_000)
    ) == {"sql": SQL, "head": HEAD}
    assert received == [
        (12, {"query": ["S"], "project": ["p"], "version": ["7"], "timeout_s": ["12.0"]})
    ]


def test_phase_log_contains_only_fixed_labels_and_numeric_measurements(monkeypatch, caplog):
    router(monkeypatch, b"private mapping SQL", status=503)
    with caplog.at_level(logging.INFO, logger=ontop_translator.__name__):
        ontop_translator.handler(preparing(project_id="private-project"), None)
    [record] = caplog.records
    assert record.getMessage() == "ontop.operation"
    assert (record.phase, record.budget_ms, record.protocol) == ("prepare", 85_000, 1)
    assert isinstance(record.elapsed_ms, int) and record.elapsed_ms >= 0
    assert "private" not in caplog.text
    serialized = json.loads(JsonLines().format(record))
    fields = ("phase", "budget_ms", "elapsed_ms", "protocol", "outcome")
    assert {key: serialized[key] for key in fields} == {
        "phase": "prepare",
        "budget_ms": 85_000,
        "elapsed_ms": record.elapsed_ms,
        "protocol": 1,
        # The preparation's fixed code: why it failed, said where its time is logged.
        "outcome": "ontop.prepare_busy",
    }
    assert "private" not in json.dumps(serialized)


@pytest.mark.parametrize(
    ("event", "outcome"),
    [
        (preparing(), "ready"),
        ({"project_id": "p", "sparql": "S"}, "sql"),
        ({"project_id": "p", "sparql": "private"}, "error"),
    ],
)
def test_the_operation_log_says_the_outcome_without_a_body(monkeypatch, caplog, event, outcome):
    router(monkeypatch)

    def opened(request, timeout):
        if b"private" in request.data:
            raise ontop_translator.URLError("private mapping body")
        return io.BytesIO(f"{HEAD}\n{SQL}\n".encode())

    monkeypatch.setattr(ontop_translator, "urlopen", opened)
    with caplog.at_level(logging.INFO, logger=ontop_translator.__name__):
        ontop_translator.handler(event, None)
    [record] = caplog.records
    assert record.outcome == outcome
    assert "private" not in JsonLines().format(record)
