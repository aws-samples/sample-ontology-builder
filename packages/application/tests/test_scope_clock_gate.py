"""Only executable plans request clock measurements; choices start no background SQL."""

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


def test_the_data_clock_starts_only_for_demanded_tables_and_reads_each_once():
    reads = []
    known = knowing()
    first, second = known.tables[:2]
    kept = {}

    def newest(_project, selected):
        reads.append([table.id for table in selected.tables])
        return {table.id: {"date": "2026-10-30"} for table in selected.tables}

    owner = SimpleNamespace(_newest_due=lambda *_: True, _newest=newest)
    measure = NewestData._measure_on_demand(owner, "project", known, kept)
    assert reads == []
    only = known.model_copy(update={"tables": [first]})
    assert measure(only)[first.id] == {"date": "2026-10-30"}
    measure(only)
    measure(known.model_copy(update={"tables": [first, second]}))
    assert reads == [[first.id], [second.id]]
    # Notes consume the accumulated cache, never another all-table measurement.
    assert kept == {first.id: {"date": "2026-10-30"}, second.id: {"date": "2026-10-30"}}


def test_nothing_due_measures_nothing():
    owner = SimpleNamespace(_newest_due=lambda *_: False, _newest=lambda *_: 1 / 0)
    assert NewestData._measure_on_demand(owner, "project", knowing(), {}) is None


def test_demand_cannot_expand_the_question_view_or_adopt_unrequested_cache_entries():
    known = knowing()
    first, outside = known.tables[:2]
    calls = []

    def newest(_project, selected):
        calls.append([table.id for table in selected.tables])
        return {first.id: {"date": "2026-10-30"}, outside.id: {"date": "2026-10-29"}}

    owner = SimpleNamespace(_newest_due=lambda *_: True, _newest=newest)
    kept = {}
    measure = NewestData._measure_on_demand(
        owner, "project", known.model_copy(update={"tables": [first]}), kept
    )
    measure(known)
    assert calls == [[first.id]]
    assert kept == {first.id: {"date": "2026-10-30"}}


def test_failed_measurement_is_not_retried_by_answer_notes_or_later_same_table_read():
    known = knowing()
    calls = []

    def failed(*_args):
        calls.append(1)
        raise RuntimeError("offline")

    kept = {known.tables[0].id: {"date": "2026-10-01"}}
    owner = SimpleNamespace(_newest_due=lambda *_: True, _newest=failed)
    measure = NewestData._measure_on_demand(owner, "project", known, kept)
    assert measure(known) == kept
    assert measure(known) == kept
    assert calls == [1]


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
    assert waited < 3 and measures == []


def test_a_multi_part_proposal_returns_without_waiting_for_the_data_clock():
    question = "단말 식별자와 상태를 각각 보여줘"
    spec = QuerySpec(answerable=False, parts=["단말 식별자 목록", "단말 상태 목록"])
    got, waited, measures = _asked(spec, question=question)
    assert got.status == "split" and got.parts == ["단말 식별자 목록", "단말 상태 목록"]
    assert waited < 3 and measures == []


def test_an_executable_plan_refreshes_its_clock_before_querying():
    offered, _, _ = _asked(listing())
    taught = term_from_option(
        offered.clarification,
        offered.clarification.options[0],
        source="conversation:scope",
        added_by="reader",
    )
    approved = apply_change(knowing(), TermAdd(term=taught))
    got, waited, seen = _asked(listing(), known=approved, release_after=0.3)
    # Its query waits for its own demanded measurement and consumes it.
    assert got.status == "answered"
    assert seen == ["start", "end"] and waited >= 0.25


def test_a_fresh_target_does_not_read_cache_again_just_because_another_table_is_stale():
    known = knowing()
    first = known.tables[0]
    kept = {first.id: {"fresh": True, "date": "2026-10-30"}}
    owner = SimpleNamespace(
        _newest_due=lambda entry, _version: not bool(entry and entry.get("fresh")),
        _newest=lambda *_: (_ for _ in ()).throw(AssertionError("No cache or SQL read")),
    )
    measure = NewestData._measure_on_demand(owner, "project", known, kept)
    assert measure is not None
    assert measure(known.model_copy(update={"tables": [first]})) == kept
