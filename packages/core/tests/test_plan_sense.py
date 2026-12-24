"""The question's sense of time (time_sense) is read by settle, which picks each metric
among its namesakes by it (settle.by_sense): the plan is told which measures settle read
it for, and those measures' nodes consume it (I1, provenance). One settle did not read
still trips I1: the check stays strict, nothing is exempted or stripped before it."""

from datetime import date
from typing import Any

import pytest
from test_query_semantics import FEB_TO_APR, PAYING

from core.query.plan import compile_plan
from core.query.plan.errors import PlanBug
from core.query.settle import by_sense
from core.query.spec import Condition, ConditionTree, Derived, Measure, QuerySpec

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
    """A figure of a table of neither events nor days' states (the subjects themselves): no
    sense of time is its own. Read as all of it, "over the period" would be answered with
    everything; refused, coded sense.no_time, before the compiler (a question never reaches
    a PlanBug). Not read at all, the stated sense is still a field no plan node took
    (I1)."""
    from test_plan_resolve import SHOP

    users = Measure(table="dw.users", aggregation="count", label="가입자")
    asked = QuerySpec(answerable=True, measures=[users], time_sense="period")
    reading = by_sense(SHOP, asked)
    assert reading.code == "sense.no_time" and "가입자" in reading.refused
    with pytest.raises(PlanBug, match="time_sense"):
        compile_plan(SHOP, asked, today_is=TODAY)


def test_the_period_asked_of_an_event_table_s_own_figure_is_what_its_aggregation_reads():
    """An event table's figure is of what happened over the period: time_sense=period is read for it
    and consumed by its aggregation; answered as the spec of no sense."""

    ad_hoc = Measure(table="dw.pay", column="amt", aggregation="sum", label="합")
    reading = by_sense(PAYING, asked(ad_hoc))
    assert not reading.refused
    assert reading.read == (0,)
    planned = compile_plan(PAYING, reading.spec, today_is=TODAY, sense_read=reading.read)
    unstated = asked(ad_hoc).model_copy(update={"time_sense": "unstated"})
    assert planned.sql == compile_plan(PAYING, unstated, today_is=TODAY).sql


@pytest.mark.parametrize("sense", ["day_state", "to_date"])
def test_a_day_s_state_or_a_total_asked_of_an_event_table_s_own_figure_is_refused(sense):
    ad_hoc = Measure(table="dw.pay", column="amt", aggregation="sum", label="합")
    reading = by_sense(PAYING, asked(ad_hoc).model_copy(update={"time_sense": sense}))
    assert reading.code == "sense.event_period"
    assert "합" in reading.refused


def test_a_snapshot_table_of_no_dated_partition_is_planned_with_no_snapshot_day():
    """A snapshot without a temporal partition key has no snapshot day to count once
    (as phase 1 read it): planned, never an IndexError."""
    from test_query_semantics import column, snapshot, table

    from core.knowledge.model import MetricKnowledge
    from core.query.spec import Dimension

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

    from core.query.spec import ColumnRef, Condition, Window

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
    from core.query.spec import Derived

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

    reading = by_sense(SHOP, _snapshot_asked("day_state"))
    assert not reading.refused
    assert reading.read == (0,)
    planned = compile_plan(SHOP, reading.spec, today_is=TODAY, sense_read=reading.read)
    unstated = compile_plan(SHOP, _snapshot_asked("unstated"), today_is=TODAY)
    assert planned.sql == unstated.sql


@pytest.mark.parametrize("sense", ["period", "to_date"])
def test_another_sense_of_a_snapshot_count_is_refused_with_a_code(sense):
    """Events over a period, or a total to date, of a table that holds each day's state:
    no figure of it is one, so the question is refused (never read as its last day)."""
    from test_plan_resolve import SHOP

    reading = by_sense(SHOP, _snapshot_asked(sense))
    assert reading.code == "sense.snapshot_state"
    assert "대상 수" in reading.refused


# Definition table sense.snapshot_period and snap.as_of: what happened over a period, asked
# of a daily snapshot's own rows. A daily holding of coins, and a daily master of members
# whose first payment day each day restates (empty until they pay).
def _daily_world():
    from test_query_semantics import column, snapshot, table

    holdings = table(
        "w.holdings",
        [
            column("base_dt", "string", "time", partition_key=True),
            column("holder_id", "string", "identifier"),
            column("coin_cd", "string", "code"),
            column("held", "bigint", "measure"),
        ],
        role="snapshot",
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-06-04"},
        earliest_partition={"base_dt": "2026-06-01"},
        key_columns=["base_dt", "holder_id", "coin_cd"],
        key_verified=True,
    )
    master = table(
        "w.members",
        [
            column("base_dt", "string", "time", partition_key=True),
            column("member_id", "string", "identifier"),
            column("state_cd", "string", "code"),
            column("first_paid_on", "date", "time"),
        ],
        role="snapshot",
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-06-04"},
        earliest_partition={"base_dt": "2026-06-01"},
        key_columns=["base_dt", "member_id"],
        key_verified=True,
    )
    return snapshot([holdings, master])


def _day(n: int) -> str:
    return f"2026-06-0{n}"


DAILY_ROWS = {
    "w.holdings": [
        (_day(1), "h1", "A", 10),
        (_day(1), "h2", "A", 5),
        (_day(1), "h1", "B", 7),
        (_day(2), "h1", "A", 12),
        (_day(2), "h2", "A", 5),
        (_day(3), "h1", "A", 3),
        (_day(4), "h1", "A", 100),  # after the period
    ],
    # m1 pays first on 06-02, m2 on 06-03, m3 before the period, m4 never; RETURN is a
    # state some days hold.
    "w.members": [
        (_day(1), "m1", "RETURN", None),
        (_day(1), "m2", "STAY", None),
        (_day(1), "m3", "STAY", date(2026, 5, 20)),
        (_day(1), "m4", "RETURN", None),
        (_day(2), "m1", "STAY", date(2026, 6, 2)),
        (_day(2), "m2", "RETURN", None),
        (_day(2), "m3", "STAY", date(2026, 5, 20)),
        (_day(2), "m4", "STAY", None),
        (_day(3), "m1", "STAY", date(2026, 6, 2)),
        (_day(3), "m2", "STAY", date(2026, 6, 3)),
        (_day(3), "m3", "RETURN", date(2026, 5, 20)),
        (_day(3), "m4", "STAY", None),
        (_day(4), "m4", "RETURN", date(2026, 6, 4)),  # after the period
    ],
}


def _period(column: str | None = None):
    from core.query.spec import ColumnRef, Period

    named = ColumnRef(table="w.members", column=column) if column else None
    return Period(start=date(2026, 6, 1), end=date(2026, 6, 3), column=named)


def _answered(spec: QuerySpec) -> list[tuple]:
    """The spec as the answer path reads it: its sense first (settle.by_sense), then
    planned, run over DAILY_ROWS."""
    from test_query_semantics import _plain, _ran, loaded

    from core.query.plan import answer_rows

    world = _daily_world()
    reading = by_sense(world, spec)
    assert not reading.refused, reading.refused
    planned = compile_plan(world, reading.spec, today_is=TODAY, sense_read=reading.read)
    own, _ = answer_rows(planned, [list(r) for r in _ran(loaded(world, DAILY_ROWS), planned.sql)])
    return sorted(tuple(_plain(v) for v in row) for row in own)


def _held(**extra) -> QuerySpec:
    held = Measure(table="w.holdings", column="held", aggregation="sum", label="보유량 합계")
    return QuerySpec(
        answerable=True, measures=[held], period=_period(), time_sense="period", **extra
    )


def test_a_holding_split_day_by_day_answers_each_day_s_holding_over_the_period():
    """(a) Refused before as sense.snapshot_state: a day's holding over a period. Split
    by a time bucket of the snapshot's day, each value is that day's: answered per day,
    the day after the period not read."""
    from core.query.spec import Dimension

    by_day = Dimension(table="w.holdings", column="base_dt", label="일", time_grain="day")
    spec = _held(dimensions=[by_day])
    assert _answered(spec) == [
        (date(2026, 6, 1), 22),
        (date(2026, 6, 2), 17),
        (date(2026, 6, 3), 3),
    ]
    # One day in each group: no days were added up, and the answer does not say so.
    reading = by_sense(_daily_world(), spec)
    planned = compile_plan(_daily_world(), reading.spec, today_is=TODAY, sense_read=reading.read)
    assert "period.snapshot" not in {n.code for n in planned.notes}


@pytest.mark.parametrize("grain", [None, "week", "month"])
def test_a_holding_added_up_over_several_days_is_still_refused(grain):
    """The states of several days added up are no figure of the period: with no time
    bucket of a day to split it, a holding asked over a period stays refused."""
    from core.query.spec import Dimension

    dims = (
        [Dimension(table="w.holdings", column="base_dt", label="기간", time_grain=grain)]
        if grain
        else []
    )
    reading = by_sense(_daily_world(), _held(dimensions=dims))
    assert reading.code == "sense.snapshot_state"
    assert "보유량 합계" in reading.refused


def test_subjects_holding_a_state_on_any_day_of_the_period_are_counted_once():
    """(b) Not refused as sense.snapshot_state: "기간 중 RETURN인 대상 수" over a daily
    master. The distinct subjects of any day of the period whose row that day holds it,
    each once (m1 on 06-01, m4 on 06-01, m2 on 06-02, m3 on 06-03; m4's 06-04 is out)."""
    from core.query.spec import Condition

    returning = Measure(
        table="w.members",
        column="member_id",
        aggregation="count_distinct",
        label="복귀 대상 수",
        filters=[Condition(table="w.members", column="state_cd", op="=", value="RETURN")],
    )
    spec = QuerySpec(answerable=True, measures=[returning], period=_period(), time_sense="period")
    assert _answered(spec) == [(4,)]


@pytest.mark.parametrize("aggregation", ["count", "count_distinct"])
def test_subjects_who_first_did_something_in_the_period_are_read_on_one_snapshot(aggregation):
    """(c) Not refused as sense.snapshot_state: "기간 중 처음 결제한 대상 수", a first
    day each snapshot restates. Read on one day (the newest the snapshot was taken on in
    the period, 06-03): m1 (06-02) and m2 (06-03), never once per day (a count of every
    day's rows would be 3), m3 (before) and m4 (after the period) out."""
    first = Measure(
        table="w.members",
        column="member_id" if aggregation == "count_distinct" else None,
        aggregation=aggregation,
        label="첫 결제 대상 수",
    )
    spec = QuerySpec(
        answerable=True,
        measures=[first],
        period=_period("first_paid_on"),
        time_sense="period",
    )
    assert _answered(spec) == [(2,)]
    unstated = spec.model_copy(update={"time_sense": "unstated"})
    assert _answered(unstated) == [(2,)]


# Definition table sense.event_day: a day's state asked of what happened (an event table's own
# figure, a daily snapshot's entries). A daily master of members whose RETURN, once
# entered, is held day after day (a lifecycle: NEW is a day's transition), and their
# payments, each met on its own day's member row (a join measured aligned).
def _lifecycle_world(aligned: bool = True):
    from test_query_semantics import column, join, snapshot, table

    from core.knowledge.model import ValueDynamics

    members = table(
        "w.members",
        [
            column("base_dt", "string", "time", partition_key=True),
            column("member_id", "string", "identifier"),
            column(
                "state_cd",
                "string",
                "code",
                values=["NEW", "STAY", "RETURN"],
                value_dynamics={
                    "RETURN": ValueDynamics(kind="sticky", held_share=0.99, pairs=7),
                    "NEW": ValueDynamics(kind="transition", held_share=0.0, pairs=7),
                    "STAY": ValueDynamics(kind="mixed", held_share=0.7, pairs=7),
                },
            ),
            column("active", "bigint", "dimension"),
            column("os_cd", "string", "code"),
            column("paid_today", "double", "measure"),
        ],
        role="snapshot",
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-06-03"},
        earliest_partition={"base_dt": "2026-06-01"},
        key_columns=["base_dt", "member_id"],
        key_verified=True,
    )
    pays = table(
        "w.pays",
        [
            column("base_dt", "string", "time", partition_key=True),
            column("member_id", "string", "identifier"),
            column("amt", "double", "measure"),
        ],
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-06-03"},
        earliest_partition={"base_dt": "2026-06-01"},
    )
    paid_by = join("w.pays", "w.members", ("member_id", "member_id"))
    if aligned:
        paid_by = paid_by.model_copy(update={"aligned_on": ("base_dt", "base_dt")})
    return snapshot([members, pays], [paid_by])


# m2 holds RETURN from 06-01; m1 and m3 enter it on 06-02, m4 (first seen 06-02) too.
LIFECYCLE_ROWS = {
    "w.members": [
        (_day(1), "m1", "STAY", 1, "A", 0.0),
        (_day(1), "m2", "RETURN", 1, "A", 30.0),
        (_day(1), "m3", "NEW", 1, "B", 0.0),
        (_day(2), "m1", "RETURN", 1, "A", 60.0),
        (_day(2), "m2", "RETURN", 1, "A", 80.0),
        (_day(2), "m3", "RETURN", 1, "B", 10.0),
        (_day(2), "m4", "RETURN", 0, "A", 55.0),
        (_day(3), "m1", "RETURN", 1, "A", 70.0),
        (_day(3), "m2", "STAY", 1, "A", 5.0),
        (_day(3), "m3", "RETURN", 0, "B", 0.0),
        (_day(3), "m4", "RETURN", 1, "A", 0.0),
    ],
    "w.pays": [
        (_day(1), "m2", 30.0),
        (_day(2), "m1", 60.0),
        (_day(2), "m2", 80.0),
        (_day(2), "m3", 10.0),
        (_day(2), "m4", 55.0),
        (_day(3), "m1", 70.0),
        (_day(3), "m2", 5.0),
    ],
}


def _returned(reading: str):
    from core.query.spec import Condition

    return Condition(table="w.members", column="state_cd", op="=", value="RETURN", reading=reading)


def _one_day(n: int = 2):
    from core.query.spec import Period

    return Period(start=date(2026, 6, n), end=date(2026, 6, n))


def _answered_in(world, spec: QuerySpec, rows) -> list[tuple]:
    from test_query_semantics import _plain, _ran, loaded

    from core.query.plan import answer_rows

    reading = by_sense(world, spec)
    assert not reading.refused, reading.refused
    planned = compile_plan(world, reading.spec, today_is=TODAY, sense_read=reading.read)
    own, _ = answer_rows(planned, [list(r) for r in _ran(loaded(world, rows), planned.sql)])
    return sorted(tuple(_plain(v) for v in row) for row in own)


def test_subjects_entering_a_state_on_a_day_with_that_day_s_amount_are_counted():
    """Not refused as sense.event_period ("그날 복귀한 유저 중 당일 50 이상 쓴 유저",
    the day's state asked): a snapshot's entries are what happened, and the question's
    grain is one day, so they are that day's. m1 and m4 entered RETURN on 06-02 with 50
    or more that day; m3 entered with 10; m2 had held it since 06-01."""
    from core.query.spec import Condition

    much = Condition(table="w.members", column="paid_today", op=">=", value="50")
    users = Measure(
        table="w.members",
        column="member_id",
        aggregation="count_distinct",
        label="복귀 후 당일 50 이상",
        filters=[much],
    )
    spec = QuerySpec(
        answerable=True,
        measures=[users],
        filters=[_returned("entries")],
        period=_one_day(),
        time_sense="day_state",
    )
    assert _answered_in(_lifecycle_world(), spec, LIFECYCLE_ROWS) == [(2,)]
    # The day's state read changes nothing of how it is counted.
    period = spec.model_copy(update={"time_sense": "period"})
    assert _answered_in(_lifecycle_world(), period, LIFECYCLE_ROWS) == [(2,)]


def test_active_subjects_entering_a_state_on_a_day_are_counted_by_their_breakdown():
    """Not refused as sense.event_period ("어제 AU 캐릭터 수" by a breakdown, an entries
    condition on the counted rows, the day's state asked): of the active members entering
    RETURN on 06-02, m1 (A) and m3 (B); m4 entered but was not active that day."""
    from core.query.spec import Condition, Dimension

    active = Condition(table="w.members", column="active", op="=", value="1")
    counted = Measure(
        table="w.members",
        aggregation="count",
        label="AU 캐릭터 수",
        filters=[active, _returned("entries")],
    )
    spec = QuerySpec(
        answerable=True,
        measures=[counted],
        dimensions=[Dimension(table="w.members", column="os_cd", label="OS")],
        period=_one_day(),
        time_sense="day_state",
    )
    assert _answered_in(_lifecycle_world(), spec, LIFECYCLE_ROWS) == [("A", 1), ("B", 1)]


def test_an_event_figure_split_day_by_day_meets_each_day_s_state_of_its_subject():
    """A day's state asked of an event table's figure split by a time bucket of a day: each
    day's payments, of the members holding RETURN on that same day (the join meets each
    row on its own day). Read on the newest day's state, 06-02 would be 125, not 205."""
    from core.query.spec import Dimension, Period

    paid = Measure(table="w.pays", column="amt", aggregation="sum", label="결제 합")
    by_day = Dimension(table="w.pays", column="base_dt", label="일", time_grain="day")
    spec = QuerySpec(
        answerable=True,
        measures=[paid],
        dimensions=[by_day],
        filters=[_returned("holders")],
        period=Period(start=date(2026, 6, 1), end=date(2026, 6, 3)),
        time_sense="day_state",
    )
    assert _answered_in(_lifecycle_world(), spec, LIFECYCLE_ROWS) == [
        (date(2026, 6, 1), 30.0),
        (date(2026, 6, 2), 205.0),
        (date(2026, 6, 3), 70.0),
    ]
    one = spec.model_copy(update={"dimensions": [], "period": _one_day()})
    assert _answered_in(_lifecycle_world(), one, LIFECYCLE_ROWS) == [(205.0,)]


def test_a_state_its_rows_meet_only_on_the_newest_day_is_refused_for_a_day():
    """A daily master joined as it is on its newest day (the join not measured aligned):
    the state of the day asked would be another day's. Refused, coded, not answered with
    06-03's states."""
    paid = Measure(table="w.pays", column="amt", aggregation="sum", label="결제 합")
    spec = QuerySpec(
        answerable=True,
        measures=[paid],
        filters=[_returned("holders")],
        period=_one_day(),
        time_sense="day_state",
    )
    reading = by_sense(_lifecycle_world(aligned=False), spec)
    assert reading.code == "sense.state_newest"
    assert "결제 합" in reading.refused and "w.members" in reading.refused


@pytest.mark.parametrize("grain", [None, "week", "month"])
@pytest.mark.parametrize("on", ["events", "entries"])
def test_what_happened_asked_as_of_a_day_with_no_day_grain_is_still_refused(on, grain):
    """Several days and no time bucket of a day: what happened "as of a day" would be a
    total running to it, which no definition gives. Still sense.event_period."""
    from core.query.spec import Dimension, Period

    if on == "events":
        figure = Measure(table="w.pays", column="amt", aggregation="sum", label="결제 합")
        filters = []
    else:
        figure = Measure(table="w.members", aggregation="count", label="복귀 수")
        filters = [_returned("entries")]
    dims = (
        [Dimension(table=figure.table, column="base_dt", label="기간", time_grain=grain)]
        if grain
        else []
    )
    spec = QuerySpec(
        answerable=True,
        measures=[figure],
        dimensions=dims,
        filters=filters,
        period=Period(start=date(2026, 6, 1), end=date(2026, 6, 3)),
        time_sense="day_state",
    )
    reading = by_sense(_lifecycle_world(), spec)
    assert reading.code == "sense.event_period"
    assert figure.label in reading.refused


def test_a_sense_read_of_figures_of_two_tables_is_consumed_in_each_part():
    """Figures of two event tables, met by user (drill-across): the sense read for both is
    consumed in the parts they are planned in, each its own (I1); the plan of no sense
    is the same SQL."""
    from test_plan_resolve import SHOP

    from core.query.spec import Dimension, Period

    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric="dw.orders.ordered", label="주문액"),
            Measure(table="dw.logs", aggregation="count", label="접속"),
        ],
        dimensions=[Dimension(table="dw.users", column="user_id", label="유저")],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
        time_sense="period",
    )
    reading = by_sense(SHOP, spec)
    assert not reading.refused and reading.read == (0, 1)
    planned = compile_plan(SHOP, reading.spec, today_is=TODAY, sense_read=reading.read)
    assert planned.bound is not None and len(planned.bound.parts) == 2
    assert all("time_sense" in m.read_with for p in planned.bound.parts for m in p.measures)
    unstated = spec.model_copy(update={"time_sense": "unstated"})
    assert planned.sql == compile_plan(SHOP, unstated, today_is=TODAY).sql


def test_a_listing_of_no_figure_with_a_stated_sense_is_not_planned_never_a_crash():
    """Its breakdowns listed, no figure: settle has no figure to read the sense of (naming
    the first of none raised IndexError); the plan says it does not plan
    a sense on a listing yet, a refusal the model is told and a later path tries. Of no
    sense, the same listing compiles."""
    from test_plan_resolve import SHOP

    from core.query.plan.errors import Unsupported
    from core.query.spec import Dimension

    listing = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table="dw.users", column="user_id", label="유저")],
        period=FEB_TO_APR,
        time_sense="period",
    )
    reading = by_sense(SHOP, listing)
    assert reading.refused == "" and reading.read == ()
    with pytest.raises(Unsupported) as refused:
        compile_plan(SHOP, reading.spec, today_is=TODAY, sense_read=reading.read)
    assert refused.value.code == "plan.unplanned"
    assert refused.value.params == {"field": "time_sense"}
    unstated = listing.model_copy(update={"time_sense": "unstated"})
    compile_plan(SHOP, unstated, today_is=TODAY)


def test_a_period_on_the_counted_table_s_own_date_is_read_for_its_rows():
    """A count of a table's own rows (the subjects themselves, no sense of time of its
    own), the question's period stated on that table's own date (the day a subject
    enrolled): the rows dated in the period are counted, said.
    A period on another table's date still has no time of the figure's to read."""
    from test_plan_resolve import SHOP

    from core.query.spec import ColumnRef

    users = Measure(table="dw.users", aggregation="count", label="가입자")
    on = FEB_TO_APR.model_copy(update={"column": ColumnRef(table="dw.users", column="signup_on")})
    asked = QuerySpec(answerable=True, measures=[users], period=on, time_sense="period")
    reading = by_sense(SHOP, asked)
    assert not reading.refused and reading.read == (0,)
    assert [n.code for n in reading.notes] == ["sense.own_date"]
    assert "signup_on" in reading.notes[0].text and "가입자" in reading.notes[0].text
    planned = compile_plan(SHOP, reading.spec, today_is=TODAY, sense_read=reading.read)
    assert "signup_on" in planned.sql
    elsewhere = on.model_copy(update={"column": ColumnRef(table="dw.orders", column="base_dt")})
    other = asked.model_copy(update={"period": elsewhere})
    assert by_sense(SHOP, other).code == "sense.no_time"


def test_a_period_said_by_each_figure_s_own_date_conditions_is_read():
    """March and April side by side: each figure's rows dated by a condition of its own, no
    period of the question's (a spec of the study, 2026-12-24: right, and refused as of no
    time). Read as those conditions say, the same as with no sense stated."""
    from test_plan_resolve import SHOP

    def within(first: str, last: str, **more: Any) -> Condition:
        said = {"table": "dw.users", "column": "signup_on", "op": "between", "value": [first, last]}
        return Condition(**(said | more))

    def joined(label: str, *filters: Any) -> Measure:
        return Measure(table="dw.users", aggregation="count", label=label, filters=list(filters))

    march, april = within("2026-03-01", "2026-03-31"), within("2026-04-01", "2026-04-30")
    asked = QuerySpec(
        answerable=True,
        measures=[
            joined("3월 가입자", march),
            joined("4월 가입자", april),
            Measure(label="비율", derive=Derived(op="ratio", of=1, other=0)),
        ],
        time_sense="period",
    )
    reading = by_sense(SHOP, asked)
    assert not reading.refused and reading.read == (0, 1) and not reading.notes
    planned = compile_plan(SHOP, reading.spec, today_is=TODAY, sense_read=reading.read)
    unstated = asked.model_copy(update={"time_sense": "unstated"})
    assert planned.sql == compile_plan(SHOP, unstated, today_is=TODAY).sql

    # A condition every figure shares dates them all.
    shared = asked.model_copy(
        update={"measures": [joined("가입자")], "filters": [march]},
    )
    assert by_sense(SHOP, shared).read == (0,)

    # One figure of all its rows: "over the period" would be answered with everything.
    whole = asked.model_copy(update={"measures": [joined("3월 가입자", march), joined("가입자")]})
    # A date left out, one of two ways, and another table's date bound no rows of the figure's.
    out = joined("가입자", march.model_copy(update={"op": "!=", "value": "2026-03-01"}))
    either = joined("가입자", ConditionTree(any_of=[march, april]))
    elsewhere = joined(
        "가입자", march.model_copy(update={"table": "dw.orders", "column": "base_dt"})
    )
    for refused in (
        whole,
        *(asked.model_copy(update={"measures": [m]}) for m in (out, either, elsewhere)),
    ):
        assert by_sense(SHOP, refused).code == "sense.no_time"
