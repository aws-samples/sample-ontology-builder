"""Figures made from aggregated ones through the plan compiler (M2), run on rows: the
calendar and its empty buckets, what is read back and where it is cut, the figures of
the answer's rows, the first n of each group, comparisons, and what does not add up
(query-compiler.md)."""

import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

from core.query.plan import PlanCompiled, PlanRefusal, answer_rows, compile_plan
from core.query.plan.check import project_of
from core.query.plan.nodes import (
    Combine,
    Derive,
    Keep,
    Meet,
    Rank,
    TimeSpine,
    Trim,
    Window,
    walk,
)
from core.query.spec import (
    ROWS_SHOWN,
    Condition,
    Derived,
    Dimension,
    Measure,
    MeasureCompare,
    Period,
    QuerySpec,
    Top,
    TopPerGroup,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _plain, _ran, column, loaded, snapshot, table

T = date(2026, 9, 27)
EVENTS = table(
    "x.events",
    [
        column("day", "date", "time"),
        column("kind", "string", "code"),
        column("amount", "double", "measure"),
        column("score", "double", "measure"),
    ],
)
TAKEN = table(
    "x.taken",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("member", "string", "identifier"),
    ],
    role="snapshot",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-03-05"},
    key_columns=["base_dt", "member"],
    key_verified=True,
)

KNOWN = snapshot([EVENTS, TAKEN])
TOTAL = Measure(table="x.events", aggregation="sum", column="amount", label="합계")
ROWS = Measure(table="x.events", aggregation="count", label="건수")
AVERAGE = Measure(table="x.events", aggregation="avg", column="score", label="평균")
KIND = Dimension(table="x.events", column="kind", label="종류")
FEB_MAR = Period(start=date(2026, 2, 1), end=date(2026, 3, 31))


def month(fill: bool = False) -> Dimension:
    return Dimension(table="x.events", column="day", label="월", time_grain="month", fill=fill)


def derived(op: str, **how) -> Measure:
    return Measure(label=op, derive=Derived(op=op, **{"of": 0, **how}))


def event(day: date, kind: str | None, amount: float | None, score: float | None = None):
    return (day, kind, amount, score)


# January is before the question (read back only); B has rows only then.
ROWS_OF = {
    "x.events": [
        event(date(2026, 1, 10), "A", 100.0, 1.0),
        event(date(2026, 1, 12), "B", 7.0, 1.0),
        event(date(2026, 2, 3), "A", 10.0, 2.0),
        event(date(2026, 3, 3), "A", 30.0, 4.0),
        event(date(2026, 3, 9), "C", 5.0, None),
    ]
}


def spec(measures, dimensions, period=FEB_MAR, **fields) -> QuerySpec:
    return QuerySpec(
        answerable=True, measures=measures, dimensions=dimensions, period=period, **fields
    )


def compiled(asked: QuerySpec, knowledge=KNOWN, rewrite=True) -> PlanCompiled:
    return compile_plan(knowledge, asked, today_is=T, rewrite=rewrite)


def answer(asked: QuerySpec, rows=ROWS_OF, knowledge=KNOWN, rewrite=True):
    """The answer's rows and what the columns carried after them say."""
    c = compiled(asked, knowledge, rewrite)
    ran = [list(r) for r in _ran(loaded(knowledge, rows), c.sql)]
    own, said = answer_rows(c, ran)
    return [tuple(_plain(v) for v in r) for r in own], said


def nodes(c: PlanCompiled, kind) -> list:
    assert c.plan is not None
    return [n for n in walk(c.plan) if isinstance(n, kind)]


def refused(asked: QuerySpec, knowledge=KNOWN) -> PlanRefusal:
    with pytest.raises(PlanRefusal) as error:
        compiled(asked, knowledge)
    return error.value


# ======================================================================================
# The lookback: computed inside, cut to the question's buckets, then the rest
# ======================================================================================


def test_a_lookback_is_read_inside_and_cut_before_a_share_is_taken():
    asked = spec([TOTAL, derived("share"), derived("previous")], [month(fill=True), KIND])
    rows, said = answer(asked)
    # February and March make 45: January's 100 is A's February previous, not a share's.
    # Asked to fill, each group of the period has each month (§2.3): C's February is 0.
    assert sorted(rows) == [
        (date(2026, 2, 1), "A", 10.0, round(10 / 45, 6), 100.0),
        (date(2026, 2, 1), "C", 0.0, 0.0, 0.0),
        (date(2026, 3, 1), "A", 30.0, round(30 / 45, 6), 10.0),
        (date(2026, 3, 1), "C", 5.0, round(5 / 45, 6), 0.0),
    ]
    # B, of January only, is no answer row, and the answer says so.
    assert [n.code for n in said] == ["groups.lookback_only"]
    assert said[0].params["names"] == "B" and said[0].params["start"] == "2026-01-01"
    c = compile_plan(KNOWN, asked, today_is=T, rewrite=False)
    # The shape is §2.3's order: Combine(question, lookback) -> calendar -> window -> trim
    # -> the share. The trimmed calendar is the answer's rows: each bucket is one.
    [combine] = nodes(c, Combine)
    [spine] = nodes(c, TimeSpine)
    [derive] = nodes(c, Derive)
    assert spine.input is combine and spine.question_start == date(2026, 2, 1)
    assert isinstance(derive.input, Trim) and isinstance(derive.input.input, Window)
    assert "period.read_back" in [n.code for n in c.notes]
    assert c.carried and c.lookback_only == "2026-01-01"
    assert "Combine" in c.explain and "Trim" in c.explain


def test_a_figure_read_back_adds_no_row_and_leaves_the_others():
    alone = spec([TOTAL, derived("share"), derived("running_total")], [month(), KIND])
    beside = alone.model_copy(
        update={"measures": [*alone.measures, derived("moving_average", periods=2)]}
    )
    without, _ = answer(alone)
    within, _ = answer(beside)
    assert sorted(r[:-1] for r in within) == sorted(without)


@pytest.mark.parametrize("by", [[], [KIND]])
def test_a_running_total_adds_up_the_answer_s_rows_alone(by):
    """D10: a bucket the calendar laid for no row is no row of the answer, and its 0 none of
    what is added up. Of a first month whose amounts are not known there is no total yet: it
    was 0, February's, which the answer does not show."""
    spring = Period(start=date(2026, 2, 1), end=date(2026, 5, 31))
    rows = {
        "x.events": [
            event(date(2026, 3, 3), "A", None),
            event(date(2026, 5, 3), "A", 4.0),
        ]
    }
    who = ["A" for _ in by]
    asked = spec([TOTAL, ROWS, derived("running_total")], [month(), *by], period=spring)
    counted = derived("running_total", of=1).model_copy(update={"label": "건수 누적"})
    asked = asked.model_copy(update={"measures": [*asked.measures, counted]})
    shown, _ = answer(asked, rows)
    assert shown == [
        (date(2026, 3, 1), *who, None, 1, None, 1),
        (date(2026, 5, 1), *who, 4.0, 1, 4.0, 2),
    ]
    # A count is known in each bucket, so its total is the same either way and reads as it did.
    read = [f.observed for w in nodes(compiled(asked), Window) for f in w.figures]
    assert read == [True, False]
    # Asked to fill, each month is a row of the answer, February's 0 the first added.
    filled, _ = answer(asked.model_copy(update={"dimensions": [month(fill=True), *by]}), rows)
    assert filled == [
        (date(2026, 2, 1), *who, 0.0, 0, 0.0, 0),
        (date(2026, 3, 1), *who, None, 1, 0.0, 1),
        (date(2026, 4, 1), *who, 0.0, 0, 0.0, 1),
        (date(2026, 5, 1), *who, 4.0, 1, 4.0, 2),
    ]


def test_a_calendar_of_the_rows_own_buckets_is_of_every_row_whatever_a_figure_counts():
    # Of no measured first day, the calendar is the buckets of the question's rows: those a
    # figure's own conditions leave out are of months and kinds of the answer too, of 0.
    only_a = TOTAL.model_copy(
        update={"filters": [Condition(table="x.events", column="kind", op="=", value="A")]}
    )
    asked = spec([only_a, ROWS], [month(), KIND], period=None)
    got, said = answer(asked)
    assert got == [
        (date(2026, 1, 1), "A", 100.0, 1),
        (date(2026, 1, 1), "B", 0, 1),
        (date(2026, 2, 1), "A", 10.0, 1),
        (date(2026, 3, 1), "A", 30.0, 1),
        (date(2026, 3, 1), "C", 0, 1),
    ]
    assert not said
    filled, _ = answer(spec([only_a], [month(fill=True), KIND], period=None))
    held = {("A", 1): 100.0, ("A", 2): 10.0, ("A", 3): 30.0}
    assert filled == [(date(2026, m, 1), k, held.get((k, m), 0)) for m in (1, 2, 3) for k in "ABC"]


def test_the_calendar_is_shown_filled_or_not():
    asked = spec([TOTAL, derived("previous")], [month()], period=None)
    far = {"x.events": [event(date(2026, 1, 5), "A", 1.0), event(date(2026, 4, 5), "A", 4.0)]}
    # Filled, every month the data covers is a row (§2.3): February and March are months
    # of 0, and April's previous is March's 0.
    covered = [
        (date(2026, 1, 1), 1.0, None),
        (date(2026, 2, 1), 0.0, 1.0),
        (date(2026, 3, 1), 0.0, 0.0),
        (date(2026, 4, 1), 4.0, 0.0),
    ]
    filled = asked.model_copy(update={"dimensions": [month(fill=True)]})
    rows, _ = answer(filled, far)
    assert rows == covered
    # Not asked to fill, the months of rows alone (empty.zero, 2026-12-08 user ruling):
    # April's previous is still March's 0, read on the calendar.
    rows, _ = answer(asked, far)
    assert rows == [covered[0], covered[3]]


# ======================================================================================
# Empty buckets: one rule (§2.3)
# ======================================================================================


def test_an_empty_bucket_the_data_covers_is_0_for_what_adds_up_and_null_for_the_rest():
    asked = spec([TOTAL, ROWS, AVERAGE], [month(fill=True)], period=FEB_MAR)
    rows, _ = answer(asked, {"x.events": [event(date(2026, 3, 3), "A", 30.0, 4.0)]})
    assert rows == [(date(2026, 2, 1), 0.0, 0, None), (date(2026, 3, 1), 30.0, 1, 4.0)]


def test_an_empty_bucket_after_the_data_s_newest_day_is_null_and_said():
    held = snapshot([EVENTS.model_copy(update={"newest_date": "2026-02-10"}), TAKEN])
    asked = spec([TOTAL, derived("previous")], [month(fill=True)], period=FEB_MAR)
    rows, _ = answer(asked, {"x.events": [event(date(2026, 1, 5), "A", 1.0)]}, held)
    assert rows == [(date(2026, 2, 1), 0.0, 1.0), (date(2026, 3, 1), None, 0.0)]
    c = compiled(asked, held)
    [spine] = nodes(c, TimeSpine)
    assert spine.figures[0].coverage.until == date(2026, 2, 10)
    assert any(n.code == "empty.after_newest" for n in c.notes)


def test_a_day_a_snapshot_was_not_taken_is_null_and_reads_null_after():
    members = Measure(table="x.taken", aggregation="count", label="인원")
    by_day = Dimension(table="x.taken", column="base_dt", label="일", time_grain="day", fill=True)
    asked = spec(
        [members, derived("previous")],
        [by_day],
        period=Period(start=date(2026, 3, 2), end=date(2026, 3, 4)),
    )
    taken = {
        "x.taken": [
            ("2026-03-01", "p1"),
            ("2026-03-02", "p1"),
            ("2026-03-02", "p2"),
            ("2026-03-04", "p1"),
        ]
    }
    rows, said = answer(asked, taken)
    assert rows == [
        (date(2026, 3, 2), 2, 1),
        (date(2026, 3, 3), None, 2),
        (date(2026, 3, 4), 1, None),
    ]
    # Said from the rows (the periods counted), as phase 1 says it: never up front.
    assert "empty.snapshot" not in [n.code for n in compiled(asked).notes]
    assert [n.code for n in said] == ["empty.snapshot_days"]


def test_a_snapshot_taken_in_every_period_says_nothing_of_its_days():
    """A snapshot's empty periods are not said up front (in most specs none is empty): one
    is said only when the rows count one."""
    members = Measure(table="x.taken", aggregation="count", label="인원")
    by_day = Dimension(table="x.taken", column="base_dt", label="일", time_grain="day", fill=True)
    asked = spec(
        [members, derived("previous")],
        [by_day],
        period=Period(start=date(2026, 3, 2), end=date(2026, 3, 3)),
    )
    taken = {"x.taken": [("2026-03-01", "p1"), ("2026-03-02", "p1"), ("2026-03-03", "p2")]}
    before = compiled(asked)
    rows, said = answer(asked, taken)
    assert said == [] and "empty.snapshot" not in [n.code for n in before.notes]
    # The counts never reach the rows shown: their columns are the outputs alone.
    assert all(len(r) == len(before.labels) for r in rows)


def test_a_moving_average_of_a_snapshot_with_no_whole_window_says_so_from_the_rows():
    members = Measure(table="x.taken", aggregation="count", label="인원")
    by_day = Dimension(table="x.taken", column="base_dt", label="일", time_grain="day", fill=True)
    asked = spec(
        [members, derived("moving_average", periods=2)],
        [by_day],
        period=Period(start=date(2026, 3, 2), end=date(2026, 3, 4)),
    )
    taken = {"x.taken": [("2026-03-02", "p1"), ("2026-03-04", "p1")]}
    _, said = answer(asked, taken)
    assert [n.code for n in said] == ["empty.snapshot_average"]


def test_a_moving_average_has_a_value_only_over_a_whole_covered_window():
    three = derived("moving_average", periods=3)
    rows = {
        "x.events": [
            event(date(2026, 2, 5), "A", 60.0, 6.0),
            event(date(2026, 3, 5), "A", 30.0, 2.0),
            event(date(2026, 5, 5), "A", 90.0, 10.0),
        ]
    }
    # Without a period the calendar is the months the data covers: two months have no
    # whole window, and April, asked to fill, is a month of 0.
    whole, _ = answer(spec([TOTAL, three], [month(fill=True)], period=None), rows)
    assert whole == [
        (date(2026, 2, 1), 60.0, None),
        (date(2026, 3, 1), 30.0, None),
        (date(2026, 4, 1), 0.0, 30.0),
        (date(2026, 5, 1), 90.0, 40.0),
    ]
    # Not asked, April is no row; May's window still reads it (empty.zero).
    unasked, _ = answer(spec([TOTAL, three], [month()], period=None), rows)
    assert unasked == [whole[0], whole[1], whole[3]]
    # With one, it reads the months before; an average's empty month is not 0 but NULL,
    # and a window holding it is NULL (§2.3). March's reaches January, before the data.
    spring = Period(start=date(2026, 3, 1), end=date(2026, 5, 31))
    scores, _ = answer(spec([AVERAGE, three], [month(fill=True)], spring), rows)
    assert scores == [
        (date(2026, 3, 1), 2.0, None),
        (date(2026, 4, 1), None, None),
        (date(2026, 5, 1), 10.0, None),
    ]
    # A window reaching past the data's newest day is no whole window.
    held = snapshot([EVENTS.model_copy(update={"newest_date": "2026-04-10"}), TAKEN])
    past, _ = answer(spec([TOTAL, three], [month(fill=True)], spring), rows, held)
    assert [r[2] for r in past] == [30.0, 30.0, None]


# ======================================================================================
# The answer's rows: derived values, n per group, comparisons, the cut
# ======================================================================================


def test_two_figures_make_a_difference_a_sum_a_ratio_and_a_change():
    two = [TOTAL, ROWS]
    asked = spec(
        [
            *two,
            derived("difference", other=1),
            derived("sum", other=1),
            derived("ratio", other=1),
            derived("change_rate", other=1),
        ],
        [KIND],
    )
    rows, _ = answer(asked)
    assert sorted(rows, key=str) == [
        ("A", 40.0, 2, 38.0, 42.0, 20.0, 19.0),
        ("C", 5.0, 1, 4.0, 6.0, 5.0, 4.0),
    ]
    c = compiled(asked)
    assert c.plan is not None
    types = [o.sql_type for o in project_of(c.plan).outputs]
    assert types == ["VARCHAR", "DOUBLE", "BIGINT", "DOUBLE", "DOUBLE", "DOUBLE", "DOUBLE"]


def test_the_first_n_of_each_group_are_its_best_ties_broken_by_the_grain():
    asked = spec(
        [ROWS],
        [month(), KIND],
        top_per_group=TopPerGroup(dimension=0, n=1),
    )
    tied = {
        "x.events": [
            event(date(2026, 2, 3), "B", 1.0),
            event(date(2026, 2, 4), "A", 1.0),
            event(date(2026, 3, 3), "A", 1.0),
            event(date(2026, 3, 4), "C", 1.0),
            event(date(2026, 3, 5), "C", 1.0),
        ]
    }
    rows, _ = answer(asked, tied)
    # February's two are tied: the grain decides (A before B), every time.
    assert rows == [(date(2026, 2, 1), "A", 1), (date(2026, 3, 1), "C", 2)]
    c = compiled(asked)
    assert nodes(c, Rank) and "top.per_group" in [n.code for n in c.notes]


def test_a_comparison_keeps_the_rows_that_hold_and_none_of_no_value():
    asked = spec(
        [AVERAGE, ROWS],
        [KIND],
        compare=[MeasureCompare(measure=0, op="<", value=10.0)],
    )
    rows, _ = answer(asked)
    # C's average is of no value: not less than 10, not kept.
    assert rows == [("A", 3.0, 2)]
    c = compiled(asked)
    assert nodes(c, Keep) and "compare.kept" in [n.code for n in c.notes]


def test_a_share_is_of_every_group_before_the_first_n_are_cut():
    asked = spec([TOTAL, derived("share")], [KIND], top=Top(n=1, lowest=True))
    rows, _ = answer(asked)
    assert rows == [("C", 5.0, round(5 / 45, 6))]


def test_a_long_calendar_keeps_its_newest_buckets_and_reads_one_more():
    start = date(2023, 1, 1)
    days = {"x.events": [event(start, "A", 1.0), event(start + timedelta(days=1100), "A", 2.0)]}
    by_day = Dimension(table="x.events", column="day", label="일", time_grain="day", fill=True)
    asked = spec([TOTAL, derived("previous")], [by_day], period=None)
    c = compiled(asked)
    assert c.newest_kept and f'"kept_at" <= {ROWS_SHOWN + 1}' in c.sql
    rows, _ = answer(asked, days)
    assert len(rows) == ROWS_SHOWN + 1
    # The row read beyond those shown is first, where the answer cuts it; the rest in
    # time order up to the newest.
    newest = start + timedelta(days=1100)
    assert rows[0][0] == newest - timedelta(days=ROWS_SHOWN)
    assert [r[0] for r in rows[1:]] == [
        newest - timedelta(days=n) for n in range(ROWS_SHOWN - 1, -1, -1)
    ]
    assert rows[-1] == (newest, 2.0, 0.0)


# ======================================================================================
# I5: what does not add up is not added up again
# ======================================================================================


def test_a_figure_that_does_not_add_up_is_neither_shared_run_nor_summed():
    for asked in (
        spec([AVERAGE, derived("share")], [KIND]),
        spec([AVERAGE, derived("running_total")], [month()]),
        spec([AVERAGE, ROWS, derived("sum", other=1)], [KIND]),
    ):
        assert refused(asked).code == "derive.not_additive"
    # A difference or a ratio of them is no adding up.
    rows, _ = answer(spec([AVERAGE, ROWS, derived("difference", other=1)], [KIND]))
    assert ("A", 3.0, 2, 1.0) in rows


def test_a_snapshot_s_counts_are_not_added_across_its_days():
    members = Measure(table="x.taken", aggregation="count", label="인원")
    distinct = Measure(table="x.taken", aggregation="count_distinct", column="member", label="고유")
    by_day = Dimension(table="x.taken", column="base_dt", label="일", time_grain="day")
    every_day = by_day.model_copy(update={"fill": True})
    days = Period(start=date(2026, 3, 1), end=date(2026, 3, 3))
    for asked in (
        spec([members, derived("running_total")], [by_day], days),
        spec(
            [distinct, derived("share")],
            [Dimension(table="x.taken", column="member", label="m")],
            days,
        ),
        spec([members, derived("share")], [by_day], days),
    ):
        assert refused(asked).code == "derive.snapshot_days"
    # Within each day, a share adds up that day's.
    one = spec(
        [distinct, derived("share", within=0)],
        [every_day, Dimension(table="x.taken", column="member", label="m")],
        days,
    )
    taken = {"x.taken": [("2026-03-01", "p1"), ("2026-03-01", "p2")]}
    # Unasked, the day taken alone (empty.zero, 2026-12-08 user ruling).
    unasked = one.model_copy(update={"dimensions": [by_day, one.dimensions[1]]})
    rows, _ = answer(unasked, taken)
    assert sorted(rows, key=repr) == [
        (date(2026, 3, 1), "p1", 1, 0.5),
        (date(2026, 3, 1), "p2", 1, 0.5),
    ]
    rows, _ = answer(one, taken)
    # Asked to fill, 3/2 and 3/3, days of the period no snapshot was taken on, are rows
    # of no value (§2.3), not days of 0 members.
    assert sorted(rows, key=repr) == [
        (date(2026, 3, 1), "p1", 1, 0.5),
        (date(2026, 3, 1), "p2", 1, 0.5),
        (date(2026, 3, 2), "p1", None, None),
        (date(2026, 3, 2), "p2", None, None),
        (date(2026, 3, 3), "p1", None, None),
        (date(2026, 3, 3), "p2", None, None),
    ]


def test_a_figure_read_along_time_needs_the_table_s_own_time_bucket():
    assert refused(spec([TOTAL, derived("previous")], [KIND])).code == "derive.no_time"


def test_a_member_s_lookback_is_checked_without_the_rule_they_may_not_see_in_every_part():
    from test_scope_rules import KEPT, REVENUE, WHOLE

    from core.query.firewall import Refused, guard_sql, source_columns, visible

    by_month = Dimension(table="dw.sales", column="base_dt", label="월", time_grain="month")
    asked = REVENUE.model_copy(
        update={
            "measures": [*REVENUE.measures, derived("previous")],
            "dimensions": [by_month],
            "period": Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
        }
    )
    everyone = compile_plan(WHOLE, asked, today_is=T)
    for scope in KEPT.values():
        seen = visible(WHOLE, scope)
        member = compile_plan(seen, asked, today_is=T)
        assert member.sql == everyone.sql and member.sql.count("EXISTS") == 2
        assert "EXISTS" not in member.checked_sql
        guard_sql(member.checked_sql, source_columns(seen), scope)
        with pytest.raises(Refused):
            guard_sql(member.sql, source_columns(seen), scope)


# A table whose first partition is known: its data starts on 2026-02-10.
DATED = table(
    "x.dated",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("kind", "string", "code"),
        column("amount", "double", "measure"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-03-31"},
    earliest_partition={"base_dt": "2026-02-10"},
)
FIRST = snapshot([DATED])
DATED_TOTAL = Measure(table="x.dated", aggregation="sum", column="amount", label="합계")
DATED_ROWS = {"x.dated": [("2026-03-03", "A", 30.0)]}


def dated_month(fill: bool = False) -> Dimension:
    return Dimension(table="x.dated", column="base_dt", label="월", time_grain="month", fill=fill)


def test_a_bucket_before_the_data_s_first_partition_is_null_and_said():
    jan_mar = Period(start=date(2026, 1, 1), end=date(2026, 3, 31))
    asked = spec([DATED_TOTAL, derived("previous")], [dated_month(fill=True)], jan_mar)
    rows, _ = answer(asked, DATED_ROWS, FIRST)
    # January is before the data; February holds its first day (covered, of no rows: 0).
    assert rows == [
        (date(2026, 1, 1), None, None),
        (date(2026, 2, 1), 0.0, None),
        (date(2026, 3, 1), 30.0, 0.0),
    ]
    said = [n for n in compiled(asked, FIRST).notes if n.code == "empty.before_earliest"]
    assert said and said[0].params["earliest"] == "2026-02-10"


def test_a_total_of_a_period_ending_before_the_first_partition_is_null_not_0():
    january = Period(start=date(2026, 1, 1), end=date(2026, 1, 31))
    rows, _ = answer(spec([DATED_TOTAL], [], january), DATED_ROWS, FIRST)
    assert rows == [(None,)]
    by_kind = Dimension(table="x.dated", column="kind", label="종류")
    counted = Measure(
        table="x.dated",
        aggregation="count",
        label="A건수",
        filters=[Condition(table="x.dated", column="kind", op="=", value="A")],
    )
    both = spec(
        [DATED_TOTAL, counted], [by_kind], Period(start=date(2026, 1, 1), end=date(2026, 3, 31))
    )
    # A period reaching into the data: its groups are covered.
    rows, _ = answer(both, {"x.dated": [("2026-03-03", "B", 5.0)]}, FIRST)
    assert rows == [("B", 5.0, 0)]
    assert "empty.before_earliest" in [n.code for n in compiled(both, FIRST).notes]


# A second table beside the events: visits by day.
VISITS = table("x.visits", [column("day", "date", "time"), column("who", "string", "identifier")])
BESIDE = snapshot([EVENTS, VISITS, TAKEN])
VISITED = Measure(table="x.visits", aggregation="count", label="방문")


def test_figures_of_two_tables_meet_on_their_own_dates_as_a_date_and_are_derived_after():
    asked = spec(
        [TOTAL, VISITED, derived("ratio", other=1), derived("previous", of=1)],
        [month()],
    )
    rows = {**ROWS_OF, "x.visits": [(date(2026, 1, 20), "u1"), (date(2026, 3, 2), "u1")]}
    found, _ = answer(asked, rows, BESIDE)
    # February: 10 of events and no visit (0, covered); March 35 and one visit. January's
    # visit is read back only.
    assert found == [
        (date(2026, 2, 1), 10.0, 0, None, 1),
        (date(2026, 3, 1), 35.0, 1, 35.0, 0),
    ]
    c = compiled(asked, BESIDE)
    [meet] = nodes(c, Meet)
    assert [p.question if isinstance(p, Combine) else p for p in meet.parts]
    assert "across.met_along" in [n.code for n in c.notes]
    # The month is the DATE its Project declares, not text (I14).
    assert project_of(c.plan).outputs[0].sql_type == "DATE"


def test_a_derived_figure_that_repeats_its_base_s_metric_is_read_as_its_derivation_alone():
    """The model wrote the base's metric again on its running total (2 csv pins, phase 1 =
    gold): the same words twice, read once. A different metric there is a contradiction,
    refused."""
    from test_query_semantics import PAY_BY_DAY, PAY_DAYS, PAYING

    from core.query.spec import Derived, Measure, QuerySpec

    base = Measure(metric="dw.pay.revenue", label="매출")
    running = Measure(label="누적", derive=Derived(op="running_total", of=0))
    plain = QuerySpec(
        answerable=True, measures=[base, running], dimensions=[PAY_BY_DAY], period=PAY_DAYS
    )
    repeated = plain.model_copy(
        update={"measures": [base, running.model_copy(update={"metric": "dw.pay.revenue"})]}
    )
    assert (
        compile_plan(PAYING, repeated, today_is=T).sql
        == compile_plan(PAYING, plain, today_is=T).sql
    )
    other = repeated.model_copy(
        update={
            "measures": [
                base,
                running.model_copy(update={"table": "dw.pay", "aggregation": "count"}),
            ]
        }
    )
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(PAYING, other, today_is=T)
    assert refused.value.code == "derive.fields"
    # Its metric's own table written on it is the same words too, as the base counts
    # them: read once, as phase 1 does.
    tabled = plain.model_copy(
        update={"measures": [base, running.model_copy(update={"table": "dw.pay"})]}
    )
    assert (
        compile_plan(PAYING, tabled, today_is=T).sql == compile_plan(PAYING, plain, today_is=T).sql
    )
    # Another table there is not.
    elsewhere = plain.model_copy(
        update={"measures": [base, running.model_copy(update={"table": "dw.users"})]}
    )
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(PAYING, elsewhere, today_is=T)
    assert refused.value.code == "derive.fields"


def test_the_periods_after_a_snapshot_s_newest_day_are_its_cover_not_missed_days():
    """A daily figure of July on data to 07-29: the two days after the newest are not
    counted as days no snapshot was taken beside the note that the data ends there (phase
    1 says neither). Said once, as the cover."""
    members = Measure(table="x.taken", aggregation="count", label="인원")
    by_day = Dimension(table="x.taken", column="base_dt", label="일", time_grain="day", fill=True)
    asked = spec([members], [by_day], period=Period(start=date(2026, 3, 2), end=date(2026, 3, 7)))
    taken = {"x.taken": [(f"2026-03-0{d}", "p1") for d in (2, 3, 4, 5)]}
    _, said = answer(asked, taken)
    plan = compiled(asked)
    assert said == [] and "empty.after_newest" in [n.code for n in plan.notes]


def test_a_period_wholly_after_a_snapshot_s_newest_day_is_said_once_as_no_data():
    """A week asked after the data's newest day is said once, not twice as no data and as
    blanks after the newest day; phase 1 says it once too."""
    members = Measure(table="x.taken", aggregation="count", label="인원")
    by_day = Dimension(table="x.taken", column="base_dt", label="일", time_grain="day", fill=True)
    asked = spec([members], [by_day], period=Period(start=date(2026, 3, 10), end=date(2026, 3, 12)))
    plan = compiled(asked)
    said = [n.code for n in [*plan.head, *plan.notes]]
    assert "period.no_data" in said and "empty.after_newest" not in said


def test_a_compare_over_a_series_read_back_in_time_is_not_taken_for_a_lookback_note():
    """The count of groups not compared (cmpu) is carried after the answer's columns; a
    plan that reads periods back and carries it is not one that carries the groups only
    the lookback holds (LOOKBACK_ONLY): no note is read from columns it does not carry
    (it raised KeyError 'lbn')."""
    asked = spec(
        [TOTAL, derived("previous", of=0)],
        [month()],
        compare=[MeasureCompare(measure=0, op=">", value=0)],
    )
    c = compiled(asked)
    assert "cmpu" in c.carried and c.lookback_only == ""
    found, _ = answer(asked)
    assert found


def test_a_ratio_of_two_tables_names_both_in_its_note_not_a_meeting_of_dates():
    """A figure of one table divided by another table's (a revenue per spend of another
    table): two parts met, said as across.met (across.met_along along time) naming both
    tables, as phase 1 says it. The plan named the numerator's table alone and said
    across.dates, a time alignment that did not happen (csv roas_by_game, 19 specs)."""
    from core.knowledge.model import MetricKnowledge

    total = MetricKnowledge(
        id="x.events.total",
        name="total",
        label="합계",
        table="x.events",
        aggregation="sum",
        target_column="amount",
        time_column="day",
    )
    visits = MetricKnowledge(
        id="x.visits.visits",
        name="visits",
        label="방문",
        table="x.visits",
        aggregation="count",
        target_column="who",
        time_column="day",
    )
    per_visit = MetricKnowledge(
        id="x.events.per_visit",
        name="per_visit",
        label="방문당 합계",
        table="x.events",
        aggregation="sum",
        target_column="amount",
        time_column="day",
        divide_by=visits.id,
    )
    known = BESIDE.model_copy(update={"metrics": [total, visits, per_visit]})
    ratio = Measure(metric=per_visit.id, label="방문당 합계")
    for dimensions, code in (([], "across.met"), ([month()], "across.met_along")):
        c = compiled(spec([ratio], dimensions), known)
        said = {n.code: n for n in c.notes}
        assert code in said and "across.dates" not in said, sorted(said)
        named = str(said[code].params["tables"])
        assert "events" in named and "visits" in named


def test_a_breakdown_on_the_bucketed_column_itself_walks_no_calendar():
    """compiler_semantics.ko.txt (oracle seed 5319): the calendar's groups by buckets run over
    the breakdowns apart from its time column; one on the column itself (its raw day
    beside its month) decides the bucket, and a calendar would make groups no row is of (a
    day of none in a month of rows, 0). The rows' groups, then, and no calendar."""
    from core.query.plan.nodes import TimeSpine

    raw = Dimension(table="x.events", column="day", label="날")
    asked = spec([ROWS], [raw, month()], period=None)
    rows = {"x.events": [event(date(2026, 2, 3), "A", 1.0), event(None, "A", 1.0)]}
    got, _ = answer(asked, rows)
    assert sorted(got, key=str) == sorted(
        [(date(2026, 2, 3), date(2026, 2, 1), 1), (None, None, 1)], key=str
    )
    assert not nodes(compiled(asked), TimeSpine)
    # A figure read along time asks a calendar it cannot have here: refused, coded.
    along = asked.model_copy(update={"measures": [ROWS, derived("previous")]})
    with pytest.raises(PlanRefusal) as refused:
        compiled(along)
    assert refused.value.code == "time.own_grouped"


def test_a_calendar_crossed_with_its_own_column_is_a_plan_bug(monkeypatch):
    """The invariant behind it (check.check_spine_groups): a calendar built so anyway."""
    from core.query.plan import derived as derived_rules
    from core.query.plan.errors import PlanBug

    monkeypatch.setattr(derived_rules, "own_time_key", lambda rows, axis: None)
    raw = Dimension(table="x.events", column="day", label="날")
    with pytest.raises(PlanBug) as bug:
        compiled(spec([ROWS], [raw, month()], period=None))
    assert bug.value.code == "bug.spine_own_time"


def test_own_time_key_is_a_figure_s_bucket_beside_a_key_on_its_column_in_any_aggregate():
    """nodes.own_time_key (§2.3; oracle 4302, 6817): in each aggregate, the time bucket and
    a key of the same column beside it (not itself, not a presence of rows elsewhere);
    an aggregate without the bucket is passed over, the ones after it still read."""
    from dataclasses import replace

    from core.query.plan.nodes import Aggregate, own_time_key

    raw = Dimension(table="x.events", column="day", label="날")
    [own] = nodes(compiled(spec([ROWS], [raw, month()], period=None)), Aggregate)
    by, bucket = own.grain
    assert own_time_key(own, bucket.name) == (bucket, by)
    # Beside a key of another column, or alone: none.
    [apart] = nodes(compiled(spec([ROWS], [KIND, month()], period=None)), Aggregate)
    assert own_time_key(apart, apart.grain[1].name) is None
    # An aggregate without the bucket: none, and passed over for the one inside it.
    without = replace(own, grain=(by,))
    assert own_time_key(without, bucket.name) is None
    assert own_time_key(replace(without, input=own), bucket.name) == (bucket, by)
    # A breakdown by presence of rows elsewhere is no value of the column.
    present = replace(by, presence=object())
    assert own_time_key(replace(own, grain=(present, bucket)), bucket.name) is None
