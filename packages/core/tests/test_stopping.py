"""A question its asker stopped stops where the answer loop next looks: before each path of
the cascade, and while a query runs (Athena's StopQueryExecution, what it scanned billed).
The stop passes every handler of a path's own failure: it is not read again, recorded as
a fall-through, nor tried by the next path."""

import sys
from datetime import date
from itertools import pairwise
from pathlib import Path as FilePath

import pytest

from adapters.warehouse import athena as athena_runs
from adapters.warehouse.athena import run_query
from core.analysis import athena
from core.analysis.athena import AthenaTarget, QueryResult
from core.query.answer import answer
from core.query.path import Path, PathAnswer
from core.stopping import Cancelled

sys.path.insert(0, str(FilePath(__file__).parent))
from test_query import SNAPSHOT, FakeModel, by_country, result_rows

ANSWERED = PathAnswer(status="answered", columns=["n"], rows=[["3"]])


def empty_figures(*_):
    """A figure with no value: the QuerySpec path reads it once more, then passes it on."""
    return QueryResult(
        columns=["d0", "d0_name", "m0"], rows=[["KR", "대한민국", None]], scanned_bytes=0
    )


def ask(model, later, run_sql, stopped):
    return answer(
        "국가별 매출",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=run_sql,
        today=date(2026, 9, 30),
        later=later,
        stopped=stopped,
    )


def test_a_stop_before_the_question_begins_asks_no_model():
    model = FakeModel(by_country().model_dump(mode="json"))
    with pytest.raises(Cancelled):
        ask(model, [], lambda *_: result_rows(), lambda: True)
    assert model.calls == []


def test_a_stop_while_the_first_path_runs_is_seen_before_the_next_path():
    stop = {"asked": False}
    tried = []

    def empty(*asked):
        stop["asked"] = True  # stopped while its query ran; the path ends on its own
        return empty_figures(*asked)

    def later(*_):
        tried.append("direct")
        return ANSWERED

    model = FakeModel(by_country().model_dump(mode="json"))
    with pytest.raises(Cancelled):
        ask(model, [Path("direct", later)], empty, lambda: stop["asked"])
    assert stop["asked"] and tried == []


def test_a_stop_raised_in_a_later_path_is_not_a_fall_through_of_it():
    def stopped_in_query(*_):
        raise Cancelled(42)

    model = FakeModel(by_country().model_dump(mode="json"))
    with pytest.raises(Cancelled) as raised:
        ask(model, [Path("direct", stopped_in_query)], empty_figures, lambda: False)
    assert raised.value.scanned_bytes == 42


def test_a_stop_raised_by_the_spec_path_s_query_is_not_read_again():
    model = FakeModel(by_country().model_dump(mode="json"))

    def stopped_in_query(*_):
        raise Cancelled(7)

    with pytest.raises(Cancelled):
        ask(model, [Path("direct", lambda *_: ANSWERED)], stopped_in_query, lambda: False)
    # One reading of the question: a failed query would be read again, a stop is not.
    assert len(model.calls) == 1


class Athena:
    """Athena's client for one query that runs until it is stopped."""

    def __init__(self) -> None:
        self.stopped: list[str] = []
        self.looks = 0

    def start_query_execution(self, **_):
        return {"QueryExecutionId": "e1"}

    def get_query_execution(self, QueryExecutionId):
        self.looks += 1
        state = "CANCELLED" if self.stopped else "RUNNING"
        scanned = 9_000 if self.stopped else 1_000
        return {
            "QueryExecution": {
                "Status": {"State": state},
                "Statistics": {"DataScannedInBytes": scanned},
            }
        }

    def stop_query_execution(self, QueryExecutionId):
        self.stopped.append(QueryExecutionId)


class Session:
    def __init__(self, client):
        self._client = client

    def client(self, _name):
        return self._client


def test_a_running_query_is_stopped_in_athena_and_what_it_scanned_is_billed(monkeypatch):
    clock = {"now": 0.0}
    monkeypatch.setattr(athena_runs, "_now", lambda: clock["now"])
    monkeypatch.setattr(athena_runs, "_sleep", lambda s: clock.__setitem__("now", clock["now"] + s))
    client = Athena()
    asked = []

    def stopped() -> bool:
        asked.append(clock["now"])
        return clock["now"] > 5

    with pytest.raises(Cancelled) as raised:
        run_query(Session(client), AthenaTarget("wg", "s3://out/"), "SELECT 1", stopped=stopped)
    assert client.stopped == ["e1"]
    # Billed what Athena counted once the stopped query ended, past what was seen.
    assert raised.value.scanned_bytes == 9_000
    # Asked every STOP_LOOK_S, not at every look at the query.
    assert len(asked) < client.looks
    assert all(b - a >= athena.STOP_LOOK_S for a, b in pairwise(asked))
