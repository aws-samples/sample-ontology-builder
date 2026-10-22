"""N-review fix 9: Ontop fails fast. A translation is given a time, and a turn whose
translation failed on Ontop's side (a 5xx, a timeout, the translator failing) asks Ontop
nothing more; a refusal of the question itself trips nothing. Synthetic."""

from application.questions.ontop_guard import SKIPPED, guarded, ontop_turn, skipping
from core.query.path import PathAnswer


def _path(translate):
    """An Ontop path that only translates: failed with its error, answered with its SQL."""

    def run(question, snapshot=None, periods=()):
        got = translate("p", 1, "SELECT ?x WHERE {}")
        if "sql" not in got:
            return PathAnswer(status="failed", message=got["error"])
        return PathAnswer(status="answered", sql=got["sql"])

    return skipping(run)


def test_a_server_error_skips_ontop_for_the_rest_of_its_turn_only():
    asked: list[str] = []

    def failing(project, version, sparql):
        asked.append(project)
        return {"error": "Ontop 500: java.lang.OutOfMemoryError"}

    path = _path(guarded(failing))
    with ontop_turn("p", "turn-1"):
        assert path("q1").status == "failed" and len(asked) == 1
        skipped = path("q2")
        assert skipped.failure_code == SKIPPED and len(asked) == 1  # not asked again
    with ontop_turn("p", "turn-2"):
        path("q3")
        assert len(asked) == 2  # another turn asks
    # Outside any turn: nothing remembered, every question asks.
    path("q4")
    path("q5")
    assert len(asked) == 4


def test_a_timeout_or_the_translator_failing_trips_the_turn_a_refusal_does_not():
    def timing_out(*_):
        raise TimeoutError("The read operation timed out")

    with ontop_turn("p", "t-timeout"):
        path = _path(guarded(timing_out))
        assert path("q").status == "failed"
        assert path("q").failure_code == SKIPPED
    refused: list[int] = []

    def refusing(*_):
        refused.append(1)
        return {"error": "Ontop 400: the query is not SPARQL 1.1"}

    with ontop_turn("p", "t-refused"):
        path = _path(guarded(refusing))
        path("q")
        path("q")
        assert len(refused) == 2


def test_the_translator_is_given_its_time_and_waited_for_that_long(monkeypatch):
    from adapters.execution import lambdas
    from adapters.execution.paths import OVERHEAD_S, lambda_translator

    called = {}

    def call(name, payload, *, read_timeout=120):
        called.update(name=name, payload=payload, read_timeout=read_timeout)
        return {"sql": "SELECT 1"}

    monkeypatch.setattr(lambdas, "call", call)
    assert lambda_translator("ontop-fn", 12)("p", 3, "S") == {"sql": "SELECT 1"}
    assert called["payload"]["timeout_s"] == 12 and called["read_timeout"] == 12 + OVERHEAD_S


def test_a_4xx_is_the_questions_own_whatever_its_body_says():
    """c550633f2 review: a 400 whose body said "refused" tripped the turn, and a valid
    question after it was never asked. A status Ontop answered with decides."""
    from application.questions.ontop_guard import service_failed

    asked: list[str] = []

    def translate(project, version, sparql):
        asked.append(sparql)
        if len(asked) == 1:
            return {"error": "Ontop 400: this query was refused because its syntax is invalid"}
        return {"sql": "SELECT 1"}

    path = _path(guarded(translate))
    with ontop_turn("p", "t-400-then-valid"):
        assert path("malformed").status == "failed"
        second = path("valid")
    assert second.status == "answered" and second.sql == "SELECT 1" and len(asked) == 2

    for question in (
        "Ontop 400: connection to the variable ?x refused",
        "Ontop 404: timeout is not a known property",
        "Ontop 422: errno",
        "Ontop이 SQL 하나로 번역하지 못했습니다 (NATIVE 2개).",
    ):
        assert not service_failed(question), question
    for service in (
        "Ontop 500: java.lang.OutOfMemoryError",
        "Ontop 503: ",
        "Ontop 408: Request Timeout",
        "Ontop 429: Too Many Requests",
        "<urlopen error [Errno 111] Connection refused>",
        "The read operation timed out",
    ):
        assert service_failed(service), service
