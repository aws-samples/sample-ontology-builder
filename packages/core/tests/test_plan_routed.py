"""A spec carrying a plan-only construct (query/plan_only.py; here a code set's, read on
each row's own day) is the plan's from the start: a refusal of the plan, or its own
mistake, is the answer, and no later path reads it the way ruled wrong. A question over
an inner query bucketed in time carries none (2026-12-08 ruling): its buckets are those
its subjects have rows in, as a later path's GROUP BY keeps them, so a later path reads
it alike."""

import sys
from datetime import date
from pathlib import Path

from core.query import plan as plan_compiler
from core.query.answer import answer
from core.query.engines import ReplayEngine
from core.query.path import Path as LaterPath
from core.query.path import PathAnswer
from core.query.plan import Unsupported, compile_plan
from core.query.plan_only import plan_only
from core.query.spec import Dimension, InnerQuery, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from oracle.generator import RandomChooser, _col, _table, world
from oracle.interpreter import interpret
from test_plan_code_set import KNOWN as CODED
from test_plan_code_set import ROWS as CODED_ROWS
from test_plan_code_set import _users
from test_plan_crash import _asked
from test_plan_resolve import SHOP, T

# Users of a country in a code set, by day: the plan's alone (code_set).
ROUTED = _users("in")
ON = date(2026, 6, 19)
PER_DAY = QuerySpec(
    answerable=True,
    over=InnerQuery(
        measures=[Measure(table="dw.orders", aggregation="sum", column="amt", label="금액")],
        dimensions=[
            Dimension(table="dw.orders", column="user_id", label="유저"),
            Dimension(table="dw.orders", column="ordered_on", label="일", time_grain="day"),
        ],
    ),
    measures=[Measure(table="over", aggregation="avg", column="m0", label="일평균")],
)


def _never_later(asked: list[str]):
    def later(question, snapshot, periods):
        asked.append(question)
        raise AssertionError("a later path read a plan-only spec")

    return [LaterPath("direct", later)]


def _routed(run_sql, later, spec=ROUTED, snapshot=CODED, today=ON):
    return answer(
        "질문",
        snapshot,
        client=None,
        model_id="m",
        run_sql=run_sql,
        today=today,
        engine=ReplayEngine(spec),
        later=later,
    )


def _never_run(*_):
    raise AssertionError("ran")


def test_a_code_set_is_routed_to_the_plan_and_an_inner_calendar_is_not():
    assert plan_only(ROUTED) == "code_set"
    assert plan_only(PER_DAY) is None


def test_the_plan_answers_it():
    found, fell, ran = _asked(ROUTED, CODED, rows=CODED_ROWS, today=ON)
    assert found.status == "answered" and fell is None
    assert ran == [compile_plan(CODED, ROUTED, today_is=ON, question="질문").sql]


def test_a_plan_crash_on_it_is_the_answer_its_record_kept_and_no_later_path_reads_it(
    monkeypatch,
):
    from core.query.plan import check

    monkeypatch.setattr(check, "unconsumed", lambda plan, spec: ["parts"])
    asked: list[str] = []
    found = _routed(_never_run, _never_later(asked))
    assert (found.status, asked) == ("not_answerable", [])
    assert [f.kind for f in found.fallthrough] == ["plan_refused"]
    assert found.refusal is not None and found.refusal.code == "plan.crash"
    assert found.plan_crash is not None
    # Said as what it is, an internal error kept with the question: not a reason of the
    # question's own (not "a count per period bucket" said of a code set's crash).
    assert found.message == "이 질문을 계산하는 중 내부 오류가 났습니다. 오류는 기록되었습니다."
    assert "버킷" not in found.message


def test_a_base_table_the_knowledge_does_not_hold_is_a_plan_bug():
    """The table the answer path runs the SQL in is one of the knowledge, an inner
    query's for a question over it; one it does not hold is the plan's bug, caught where
    it compiles, never at the run."""
    import pytest

    from core.query.plan import PlanBug, _base_table
    from core.query.plan.resolve import resolve

    bound = resolve(SHOP, PER_DAY, today=T)
    assert _base_table(SHOP, bound) == "dw.orders"
    held = SHOP.model_copy(update={"tables": [t for t in SHOP.tables if t.id != "dw.orders"]})
    with pytest.raises(PlanBug) as bug:
        _base_table(held, bound)
    assert bug.value.code == "bug.base_table"


def _refused_plan(monkeypatch):
    def refused(*_, **__):
        raise Unsupported("plan.unplanned", field="filters")

    monkeypatch.setattr(plan_compiler, "compile_plan", refused)


def test_a_refusal_of_the_plan_is_the_answer_and_no_later_path_reads_it(monkeypatch):
    _refused_plan(monkeypatch)
    asked: list[str] = []
    found = _routed(_never_run, _never_later(asked))
    assert found.status == "not_answerable" and asked == []
    assert [f.kind for f in found.fallthrough] == ["plan_refused"]
    assert found.message == Unsupported("plan.unplanned", field="filters").text


def test_a_refusal_of_an_inner_calendar_goes_on_to_a_later_path(monkeypatch):
    # Its days are those of rows (2026-12-08 ruling): a later path's GROUP BY reads them
    # alike, so the plan's refusal holds it from none.
    _refused_plan(monkeypatch)
    asked: list[str] = []

    def later(question, snapshot, periods):
        asked.append(question)
        return PathAnswer(status="answered", sql="SELECT 1", columns=["n"], rows=[["1"]])

    found = _routed(_never_run, [LaterPath("direct", later)], PER_DAY, SHOP, T)
    assert asked == ["질문"]
    assert found.status == "answered", found.message
    assert "plan_refused" not in [f.kind for f in found.fallthrough]


def test_the_inner_calendar_counts_the_days_of_rows_as_the_interpreter_does():
    # p1 paid 2 on 7/1 and 4 on 7/3: a day's mean is over the days it paid on, 3; the 7/2
    # it did not pay on is no row of the inner query (it was, as a 0: a mean of 2).
    pay = _table(
        "o.pay",
        [
            _col("paid_on", "date", "time"),
            _col("player_id", "string", "identifier"),
            _col("amt", "double", "measure"),
        ],
    )
    snapshot = world(RandomChooser(0)).snapshot.model_copy(
        update={"tables": [pay], "joins": [], "metrics": []}
    )
    rows = {"o.pay": [(date(2026, 7, 1), "p1", 2.0), (date(2026, 7, 3), "p1", 4.0)]}
    spec = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=[Measure(table="o.pay", aggregation="sum", column="amt", label="합")],
            dimensions=[
                Dimension(table="o.pay", column="player_id", label="대상"),
                Dimension(table="o.pay", column="paid_on", label="일", time_grain="day"),
            ],
        ),
        measures=[Measure(table="over", aggregation="avg", column="m0", label="일평균")],
    )
    assert [r.values for r in interpret(snapshot, spec, rows).rows] == [(3.0,)]
    out = differ(snapshot, spec, rows)
    assert out.kind == "match", (out.kind, out.detail)


def test_a_plan_only_answer_that_fails_to_run_or_comes_back_empty_reaches_no_later_path():
    from core.analysis.athena import QueryFailed, QueryResult

    def failing(*_):
        raise QueryFailed("boom")

    asked: list[str] = []
    found = _routed(failing, _never_later(asked))
    assert (found.status, asked) == ("not_answerable", [])
    assert [f.kind for f in found.fallthrough] == ["plan_refused"]
    # Figures all empty: the plan's answer stands, said, and no later path is asked.
    empty = QueryResult(columns=["day", "users"], rows=[["2026-06-18", None]], scanned_bytes=0)
    found = _routed(lambda *_: empty, _never_later(asked))
    assert (found.status, asked) == ("answered", [])
    assert [f.kind for f in found.fallthrough] == ["plan_refused"]
