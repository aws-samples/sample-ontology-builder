"""The newest-date measure runs beside the model's plan: an executable query reads it
without waiting after planning, a multi-part proposal and an early scope ask return
without waiting for it at all (04ad3d533 review 1)."""

import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from application.questions.newest_data import NewestData
from application.questions.question_runner import QuestionRunner
from core.analysis.athena import QueryResult
from core.knowledge.edit import TermAdd, apply_change
from core.query.engines import ReplayEngine
from core.query.service_choice import asked_by_person
from core.query.spec import QuerySpec
from core.query.terms import term_from_option

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_default_filter import ROWS, T, knowing
from test_query_semantics import _ran, loaded
from test_row_scope_preflight import QUESTION, listing


def test_the_data_clock_is_measured_beside_the_plan_and_read_once():
    started = threading.Event()
    reads = []

    def newest(*args):
        reads.append(args)
        started.set()
        return {"table": {"date": "2026-10-30"}}

    owner = SimpleNamespace(_newest_due=lambda *_: True, _newest=newest)
    snapshot = SimpleNamespace(version=1, tables=[SimpleNamespace(id="table")])
    measured = NewestData._measured_beside(owner, "project", snapshot, {})
    # Started before anything reads it: the model's plan is written meanwhile.
    assert started.wait(2)
    assert measured() == {"table": {"date": "2026-10-30"}}
    assert measured() == {"table": {"date": "2026-10-30"}}
    assert reads == [("project", snapshot)]


def test_nothing_due_measures_nothing():
    owner = SimpleNamespace(_newest_due=lambda *_: False, _newest=lambda *_: 1 / 0)
    snapshot = SimpleNamespace(version=1, tables=[SimpleNamespace(id="table")])
    assert NewestData._measured_beside(owner, "project", snapshot, {}) is None


def _asked(spec: QuerySpec, *, question: str = QUESTION, known=None, release_after=None):
    held, measures = threading.Event(), []
    runner = QuestionRunner(
        questions=None,
        knowledge=None,
        artifacts=None,
        sources=None,
        model_id="m",
        model_client=lambda: None,
        query_factory=lambda *_: None,
        review=False,
    )
    runner._kept_newest = lambda *_: {}
    runner._newest_due = lambda *_: True

    def newest(*_):
        measures.append("start")
        held.wait(10)  # measuring until the test lets it go
        measures.append("end")
        return {}

    runner._newest = newest
    known = known or knowing()
    db = loaded(known, ROWS)

    def sql(*_args, **_kwargs):
        def run(_table, text, *_checked, **_limits):
            rows = [[None if v is None else str(v) for v in r] for r in _ran(db, text)]
            return QueryResult([f"c{i}" for i in range(len(rows[0]) if rows else 1)], rows, 0)

        return run

    runner.sql_runner = sql
    try:
        started = time.monotonic()
        if release_after is not None:
            threading.Timer(release_after, held.set).start()
        with asked_by_person(question):
            got = runner.ask("p", question, known, today=T, engine=ReplayEngine(spec))
        waited = time.monotonic() - started
        seen = list(measures)  # before the measurement is let go
    finally:
        held.set()
        db.close()
    return got, waited, seen


def test_an_early_scope_ask_returns_without_waiting_for_the_data_clock():
    got, waited, measures = _asked(listing())
    assert got.status == "needs_clarification"
    # Returned while the measurement was held (10 s had it waited).
    assert waited < 3 and "end" not in measures


def test_a_multi_part_proposal_returns_without_waiting_for_the_data_clock():
    question = "단말 식별자와 상태를 각각 보여줘"
    spec = QuerySpec(answerable=False, parts=["단말 식별자 목록", "단말 상태 목록"])
    got, waited, measures = _asked(spec, question=question)
    assert got.scope_selection is not None
    assert waited < 3 and "end" not in measures


def test_an_executable_plan_reads_the_data_clock_measured_beside_it():
    offered, _, _ = _asked(listing())
    taught = term_from_option(
        offered.clarification,
        offered.clarification.options[0],
        source="conversation:scope",
        added_by="reader",
    )
    approved = apply_change(knowing(), TermAdd(term=taught))
    got, waited, seen = _asked(listing(), known=approved, release_after=0.3)
    # Its query waited for the measure begun beside the plan, and read it.
    assert got.status == "answered"
    assert seen == ["start", "end"] and waited >= 0.25
