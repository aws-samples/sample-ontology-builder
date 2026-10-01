"""The question's sense of time (time_sense) is read by settle, which picks each metric
among its namesakes by it (settle.by_sense): the plan is told which measures settle read
it for, and those measures' nodes consume it (I1, provenance). One settle did not read
still trips I1: the check stays strict, nothing is exempted or stripped before it."""

from datetime import date

import pytest
from test_query_semantics import FEB_TO_APR, PAYING

from knoria_core.query.plan import compile_plan
from knoria_core.query.plan.errors import PlanBug
from knoria_core.query.settle import by_sense
from knoria_core.query.spec import Measure, QuerySpec

TODAY = date(2026, 9, 27)


def asked(*measures):
    return QuerySpec(
        answerable=True, measures=list(measures), period=FEB_TO_APR, time_sense="period"
    )


def test_a_sense_settle_read_is_consumed_by_the_measures_it_was_read_for():
    reading = by_sense(PAYING, asked(Measure(metric="dw.pay.revenue", label="매출")))
    assert reading.read == (0,)
    compile_plan(PAYING, reading.spec, today_is=TODAY, sense_read=reading.read)
    # Not told: the field is set and no node consumed it.
    with pytest.raises(PlanBug, match="time_sense"):
        compile_plan(PAYING, reading.spec, today_is=TODAY)


def test_a_sense_no_metric_was_read_by_still_trips_i1():
    ad_hoc = Measure(table="dw.pay", column="amt", aggregation="sum", label="합")
    reading = by_sense(PAYING, asked(ad_hoc))
    assert reading.read == ()
    with pytest.raises(PlanBug, match="time_sense"):
        compile_plan(PAYING, reading.spec, today_is=TODAY, sense_read=reading.read)


def test_a_snapshot_table_of_no_dated_partition_is_planned_as_phase_1_reads_it():
    """A snapshot without a temporal partition key has no snapshot day to count once
    (as phase 1's single.py reads it): planned, never an IndexError."""
    from test_query_semantics import column, snapshot, table

    from knoria_core.knowledge.model import MetricKnowledge
    from knoria_core.query.spec import Dimension

    daily = table(
        "dw.daily",
        [column("day", "date", "time"), column("player", "string", "identifier")],
        role="snapshot",
    )
    active = MetricKnowledge(
        id="dw.daily.active",
        name="active",
        label="활동",
        table="dw.daily",
        aggregation="count_distinct",
        target_column="player",
        time_column="day",
    )
    by_day = Dimension(table="dw.daily", column="day", label="일", time_grain="day", fill=True)
    asked = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.daily.active", label="활동")],
        dimensions=[by_day],
        period=FEB_TO_APR,
    )
    compile_plan(snapshot([daily], metrics=[active]), asked, today_is=TODAY)


def test_a_window_anchored_on_another_table_per_their_shared_subject_reaches_it_each_its_own_way():
    """A window over sessions anchored on the latest patch of the same game: the anchor's
    pick reads patches -> games, the counted rows sessions -> games. Two tables, each its
    own way to the subject they share, in two scopes: no ambiguous path (I6 per scope)."""
    from test_query_semantics import column, join, snapshot, table

    from knoria_core.query.spec import ColumnRef, Condition, Window

    games = table(
        "g.games",
        [column("game_id", "bigint", "identifier"), column("game_name", "string", "attribute")],
        role="dimension",
        key_columns=["game_id"],
        key_verified=True,
    )
    sessions = table(
        "g.sessions",
        [
            column("game_id", "bigint", "identifier"),
            column("session_date", "date", "time"),
            column("duration", "double", "measure"),
        ],
    )
    patches = table(
        "g.patches",
        [column("game_id", "bigint", "identifier"), column("release_date", "date", "time")],
    )
    knowing = snapshot(
        [games, sessions, patches],
        [
            join("g.sessions", "g.games", ("game_id", "game_id")),
            join("g.patches", "g.games", ("game_id", "game_id")),
        ],
    )
    before = Window(
        column=ColumnRef(table="g.sessions", column="session_date"),
        anchor=ColumnRef(table="g.patches", column="release_date"),
        anchor_pick="latest",
        anchor_filters=[Condition(table="g.games", column="game_name", op="=", value="A")],
        per="g.games",
        start_days=-7,
        end_days=0,
    )
    after = before.model_copy(update={"start_days": 0, "end_days": 7})
    from knoria_core.query.spec import Derived

    def mean(label, window):
        return Measure(
            table="g.sessions", column="duration", aggregation="avg", label=label, window=window
        )

    asked = QuerySpec(
        answerable=True,
        measures=[
            mean("패치 전 7일", before),
            mean("패치 후 7일", after),
            Measure(label="차이", derive=Derived(op="difference", of=1, other=0)),
        ],
        filters=[Condition(table="g.games", column="game_name", op="=", value="A")],
    )
    compile_plan(knowing, asked, today_is=TODAY, question="A 게임 패치 전후 7일")
