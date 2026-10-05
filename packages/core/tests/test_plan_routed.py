"""A question over an inner query whose figure is bucketed in time is the plan's from the
start (shadow.routed, over.inner_calendar; Q1, e5 2026-10-02): its empty buckets count,
which phase 1 and a later path would leave out. Phase 1 never compiles it, the plan
answers it whatever KNORIA_PLAN_SHAPES says, and a refusal of the plan is the answer: no
later path reads it the way ruled wrong."""

import logging
import sys
from datetime import date
from pathlib import Path

from knoria_core.query import plan as plan_compiler
from knoria_core.query.answer import answer
from knoria_core.query.engines import ReplayEngine
from knoria_core.query.path import Path as LaterPath
from knoria_core.query.plan import Unsupported, compile_plan
from knoria_core.query.plan.shadow import OFF
from knoria_core.query.plan_only import plan_only
from knoria_core.query.spec import Dimension, InnerQuery, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from oracle.generator import RandomChooser, _col, _table, world
from oracle.interpreter import interpret
from test_plan_resolve import SHOP, T
from test_plan_shadow import _asked, _lines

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


def test_an_inner_query_bucketed_in_time_is_routed_to_the_plan():
    assert plan_only(PER_DAY) == "over.inner_calendar"
    assert plan_only(PER_DAY.model_copy(update={"over": None})) is None


def test_phase_1_refuses_it_and_the_plan_answers_it_unswitched(caplog):
    caplog.set_level(logging.INFO, logger="knoria_core.query.plan.shadow")
    found, ran = _asked(PER_DAY, OFF)
    assert found.status == "answered"
    assert ran == [compile_plan(SHOP, PER_DAY, today_is=T).sql]
    [line] = _lines(caplog)
    assert (line["ran"], line["phase1_code"]) == ("plan", "spec.plan_only")


def test_a_refusal_of_the_plan_is_the_answer_and_no_later_path_reads_it(monkeypatch):
    def refused(*_, **__):
        raise Unsupported("plan.unplanned", field="over")

    monkeypatch.setattr(plan_compiler, "compile_plan", refused)
    asked: list[str] = []

    def later(question, snapshot, periods):
        asked.append(question)
        raise AssertionError("a later path read a routed spec")

    found = answer(
        "질문",
        SHOP,
        client=None,
        model_id="m",
        run_sql=lambda *_: (_ for _ in ()).throw(AssertionError("ran")),
        today=T,
        engine=ReplayEngine(PER_DAY),
        later=[LaterPath("direct", later)],
    )
    assert found.status == "not_answerable" and asked == []
    assert [f.kind for f in found.fallthrough] == ["plan_refused"]
    assert found.message == str(Unsupported("plan.unplanned", field="over"))


def test_the_inner_calendar_counts_its_empty_buckets_as_the_interpreter_does():
    # p1 paid 2 on 7/1 and 4 on 7/3: a day's mean over its calendar is 2, not 3.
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
    assert [r.values for r in interpret(snapshot, spec, rows).rows] == [(2.0,)]
    out = differ(snapshot, spec, rows, "plan")
    assert out.kind == "match", (out.kind, out.detail)


def _never_later(asked: list[str]):
    def later(question, snapshot, periods):
        asked.append(question)
        raise AssertionError("a later path read a plan-only spec")

    return [LaterPath("direct", later)]


def test_a_plan_only_answer_that_fails_to_run_or_comes_back_empty_reaches_no_later_path():
    from knoria_core.analysis.athena import QueryFailed, QueryResult

    def failing(*_):
        raise QueryFailed("boom")

    asked: list[str] = []
    found = answer(
        "질문",
        SHOP,
        client=None,
        model_id="m",
        run_sql=failing,
        today=T,
        engine=ReplayEngine(PER_DAY),
        later=_never_later(asked),
    )
    assert (found.status, asked) == ("not_answerable", [])
    assert [f.kind for f in found.fallthrough] == ["plan_refused"]
    # Figures all empty: the plan's answer stands, said, and no later path is asked.
    empty = QueryResult(columns=["m0"], rows=[[None]], scanned_bytes=0)
    found = answer(
        "질문",
        SHOP,
        client=None,
        model_id="m",
        run_sql=lambda *_: empty,
        today=T,
        engine=ReplayEngine(PER_DAY),
        later=_never_later(asked),
    )
    assert (found.status, asked) == ("answered", [])
    assert [f.kind for f in found.fallthrough] == ["plan_refused"]
