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


def test_a_sense_no_figure_has_a_time_for_is_refused_coded_before_either_compiler():
    """A figure of a table of neither events nor days' states (the subjects themselves):
    no sense of time is its own. Read as all of it, "over the period" would be answered
    with everything; refused, coded sense.no_time, before either compiler (d5,
    2026-10-03, in place of e5's "still trips I1": a question never reaches a PlanBug).
    Not read at all, the stated sense is still a field no plan node took (I1)."""
    from test_plan_resolve import SHOP

    users = Measure(table="dw.users", aggregation="count", label="가입자")
    asked = QuerySpec(answerable=True, measures=[users], time_sense="period")
    reading = by_sense(SHOP, asked)
    assert reading.code == "sense.no_time" and "가입자" in reading.refused
    with pytest.raises(PlanBug, match="time_sense"):
        compile_plan(SHOP, asked, today_is=TODAY)


def test_the_period_asked_of_an_event_table_s_own_figure_is_what_its_aggregation_reads():
    """(e5's ruling of 2026-10-01, in place of "still trips I1" for this case.) An event
    table's figure is of what happened over the period: time_sense=period is read for it
    and consumed by its aggregation; both compilers answer it as the spec of no sense."""
    from knoria_core.query.compiler import compile_spec

    ad_hoc = Measure(table="dw.pay", column="amt", aggregation="sum", label="합")
    reading = by_sense(PAYING, asked(ad_hoc))
    assert not reading.refused
    assert reading.read == (0,)
    planned = compile_plan(PAYING, reading.spec, today_is=TODAY, sense_read=reading.read)
    unstated = asked(ad_hoc).model_copy(update={"time_sense": "unstated"})
    assert planned.sql == compile_plan(PAYING, unstated, today_is=TODAY).sql
    assert compile_spec(PAYING, reading.spec).sql == compile_spec(PAYING, unstated).sql


@pytest.mark.parametrize("sense", ["day_state", "to_date"])
def test_a_day_s_state_or_a_total_asked_of_an_event_table_s_own_figure_is_refused(sense):
    ad_hoc = Measure(table="dw.pay", column="amt", aggregation="sum", label="합")
    reading = by_sense(PAYING, asked(ad_hoc).model_copy(update={"time_sense": sense}))
    assert reading.code == "sense.event_period"
    assert "합" in reading.refused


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


SNAPSHOT_COUNT = Measure(table="dw.daily", aggregation="count", label="대상 수")


def _snapshot_asked(sense: str) -> QuerySpec:
    return QuerySpec(answerable=True, measures=[SNAPSHOT_COUNT], time_sense=sense)


def test_a_day_s_state_asked_of_a_snapshot_count_is_what_its_day_selection_reads():
    """A snapshot's count is of one day (its newest, or the last of each bucket): that is
    what time_sense=day_state asks, so the day selection consumes it. Both compilers
    answer it as they answer the count asked with no sense."""
    from test_plan_resolve import SHOP

    from knoria_core.query.compiler import compile_spec

    reading = by_sense(SHOP, _snapshot_asked("day_state"))
    assert not reading.refused
    assert reading.read == (0,)
    planned = compile_plan(SHOP, reading.spec, today_is=TODAY, sense_read=reading.read)
    unstated = compile_plan(SHOP, _snapshot_asked("unstated"), today_is=TODAY)
    assert planned.sql == unstated.sql
    assert (
        compile_spec(SHOP, reading.spec).sql == compile_spec(SHOP, _snapshot_asked("unstated")).sql
    )


@pytest.mark.parametrize("sense", ["period", "to_date"])
def test_another_sense_of_a_snapshot_count_is_refused_with_a_code(sense):
    """Events over a period, or a total to date, of a table that holds each day's state:
    no figure of it is one, so the question is refused (never read as its last day)."""
    from test_plan_resolve import SHOP

    reading = by_sense(SHOP, _snapshot_asked(sense))
    assert reading.code == "sense.snapshot_state"
    assert "대상 수" in reading.refused
