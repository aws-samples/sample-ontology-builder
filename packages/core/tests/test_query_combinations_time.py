"""Figures read along time beside the others, run on rows: what a lookback reads before
the question's start stays with the figures that read it, a snapshot's days are not
added up as if its subjects were new each day, and a long series keeps its newest rows.
"""

import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from core.knowledge.model import MetricKnowledge
from core.query.answer import answer
from core.query.notes import texts
from core.query.plan import PlanRefusal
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
from test_query import FakeModel, stated
from test_query_semantics import DAILY_USERS, column, compiled, on_duck, run, snapshot, table


def every_bucket(d: Dimension) -> Dimension:
    """A time dimension asked to fill: every bucket of the calendar a row, one of no rows
    too. The tests of the calendar's own rules ask it; unasked, a bucket is a row only
    where its group has rows (empty.zero, 2026-12-08 user ruling)."""
    return d.model_copy(update={"fill": True})


SALES = table(
    "x.sales",
    [
        column("day", "date", "time"),
        column("country", "string", "code"),
        column("guid", "string", "identifier"),
        column("amt", "double", "measure"),
        column("score", "double", "measure"),
    ],
)
REVENUE = MetricKnowledge(
    id="x.sales.revenue",
    name="revenue",
    label="매출",
    table="x.sales",
    aggregation="sum",
    target_column="amt",
    time_column="day",
)
SHOPPED = snapshot([SALES], metrics=[REVENUE])
REV = Measure(metric="x.sales.revenue", label="매출")
AVERAGE = Measure(aggregation="avg", table="x.sales", column="score", label="평균점수")
COUNTRY = Dimension(table="x.sales", column="country", label="국가")
JAN_FEB = Period(start=date(2026, 1, 1), end=date(2026, 2, 28))


def by(grain: str, fill: bool = False) -> Dimension:
    return Dimension(table="x.sales", column="day", label=grain, time_grain=grain, fill=fill)


def derived(op: str, label: str, **how) -> Measure:
    return Measure(label=label, derive=Derived(op=op, of=0, **how))


def sale(day: date, country: str, amt: float, score: float | None = None) -> tuple:
    return (day, country, "u1", amt, score)


def spec(measures, dimensions, period=JAN_FEB, **extra) -> QuerySpec:
    return QuerySpec(
        answerable=True, measures=measures, dimensions=dimensions, period=period, **extra
    )


# Of no partition, its first and newest days measured: the data covers 2/10 to 4/20.
MEASURED = snapshot(
    [SALES.model_copy(update={"earliest_date": "2026-02-10", "newest_date": "2026-04-20"})],
    metrics=[REVENUE],
)
MEASURED_ROWS = {
    "x.sales": [sale(date(2026, 2, 12), "KR", 10.0, 4.0), sale(date(2026, 4, 3), "KR", 30.0, 2.0)]
}


def test_a_table_s_measured_days_are_the_months_of_its_calendar_and_its_cover():
    # Without a period, the months the data covers, asked to fill: March, of no sale, is 0
    # of revenue and no average score; nothing is said to be unmeasured.
    whole = spec([REV], [by("month", fill=True)], period=None)
    assert run(MEASURED, whole, MEASURED_ROWS) == [
        (date(2026, 2, 1), 10.0),
        (date(2026, 3, 1), 0.0),
        (date(2026, 4, 1), 30.0),
    ]
    assert [n.code for n in compiled(MEASURED, whole).notes] == []
    scores = spec([AVERAGE], [by("month", fill=True)], period=None)
    assert run(MEASURED, scores, MEASURED_ROWS) == [
        (date(2026, 2, 1), 4.0),
        (date(2026, 3, 1), None),
        (date(2026, 4, 1), 2.0),
    ]
    # Unasked, the months of sales alone (empty.zero, 2026-12-08 user ruling).
    unasked = spec([REV, AVERAGE], [by("month")], period=None)
    assert run(MEASURED, unasked, MEASURED_ROWS) == [
        (date(2026, 2, 1), 10.0, 4.0),
        (date(2026, 4, 1), 30.0, 2.0),
    ]
    # A period past the cover: its months before the first day and after the newest are
    # rows of no value asked to fill, and said (§2.3 rule 2).
    wider = spec(
        [REV],
        [by("month", fill=True)],
        period=Period(start=date(2026, 1, 1), end=date(2026, 5, 31)),
    )
    assert run(MEASURED, wider, MEASURED_ROWS) == [
        (date(2026, 1, 1), None),
        (date(2026, 2, 1), 10.0),
        (date(2026, 3, 1), 0.0),
        (date(2026, 4, 1), 30.0),
        (date(2026, 5, 1), None),
    ]
    codes = {n.code for n in compiled(MEASURED, wider).notes}
    assert {"empty.before_earliest", "empty.after_newest"} <= codes


def test_a_change_over_the_data_s_cover_reads_no_month_before_it():
    # With no period the calendar is the months the data covers, and nothing is before
    # them: February's change is none, and there is no January row.
    asked = spec([REV, derived("change_rate", "증감")], [by("month", fill=True)], period=None)
    assert run(MEASURED, asked, MEASURED_ROWS) == [
        (date(2026, 2, 1), 10.0, None),
        (date(2026, 3, 1), 0.0, -1.0),
        (date(2026, 4, 1), 30.0, None),
    ]
    # Unasked, March is no row; April's change is still of March's 0 (empty.zero).
    unasked = spec([REV, derived("change_rate", "증감")], [by("month")], period=None)
    assert run(MEASURED, unasked, MEASURED_ROWS) == [
        (date(2026, 2, 1), 10.0, None),
        (date(2026, 4, 1), 30.0, None),
    ]


# December is read back only for the figures before the question's start.
MONTHS = {
    "x.sales": [
        sale(date(2025, 12, 5), "KR", 1000.0),
        sale(date(2026, 1, 5), "KR", 10.0),
        sale(date(2026, 1, 5), "JP", 50.0),
        sale(date(2026, 2, 5), "KR", 30.0),
        sale(date(2026, 2, 5), "JP", 20.0),
    ]
}


def test_a_share_beside_the_period_before_is_of_the_question_s_total():
    found = run(
        SHOPPED,
        spec([REV, derived("share", "비중"), derived("previous", "직전")], [by("month"), COUNTRY]),
        MONTHS,
    )
    # Jan..Feb make 110; December's 1000 is KR's January previous, not a part of the total.
    assert sorted(found) == [
        (date(2026, 1, 1), "JP", 50.0, round(50 / 110, 6), 0.0),
        (date(2026, 1, 1), "KR", 10.0, round(10 / 110, 6), 1000.0),
        (date(2026, 2, 1), "JP", 20.0, round(20 / 110, 6), 50.0),
        (date(2026, 2, 1), "KR", 30.0, round(30 / 110, 6), 10.0),
    ]


def test_a_share_within_a_group_beside_a_moving_average_is_of_the_question_s_months():
    found = run(
        SHOPPED,
        spec(
            [REV, derived("share", "비중", within=1), derived("moving_average", "이동", periods=2)],
            [by("month"), COUNTRY],
        ),
        MONTHS,
    )
    # KR's Jan..Feb make 40 and JP's 70; KR's January average reads December: (1000+10)/2.
    assert sorted(found) == [
        (date(2026, 1, 1), "JP", 50.0, round(50 / 70, 6), 25.0),
        (date(2026, 1, 1), "KR", 10.0, 0.25, 505.0),
        (date(2026, 2, 1), "JP", 20.0, round(20 / 70, 6), 35.0),
        (date(2026, 2, 1), "KR", 30.0, 0.75, 20.0),
    ]


def test_each_group_s_first_beside_the_period_before_is_of_the_question_s_periods():
    found = run(
        SHOPPED,
        spec(
            [REV, derived("previous", "직전")],
            [by("month"), COUNTRY],
            top_per_group=TopPerGroup(dimension=1, n=1),
        ),
        MONTHS,
    )
    # KR's December is read back, not KR's best month: KR keeps February.
    assert sorted(found) == [
        (date(2026, 1, 1), "JP", 50.0, 0.0),
        (date(2026, 2, 1), "KR", 30.0, 10.0),
    ]


# A country only in December (CN) and one only in February (US): a lookback adds neither
# a group nor a figure to the question's.
AROUND = {
    "x.sales": [
        *MONTHS["x.sales"],
        sale(date(2025, 12, 9), "CN", 500.0),
        sale(date(2026, 2, 9), "US", 5.0),
    ]
}
SHAPES = {
    "share": dict(measures=[REV, derived("share", "비중")]),
    "share within a month": dict(measures=[REV, derived("share", "비중", within=0)]),
    "share within a country": dict(measures=[REV, derived("share", "비중", within=1)]),
    "running total": dict(measures=[REV, derived("running_total", "누적")]),
    "difference": dict(
        measures=[
            REV,
            Measure(label="건수", aggregation="count", table="x.sales"),
            Measure(label="차", derive=Derived(op="difference", of=0, other=1)),
        ]
    ),
    "each country's first": dict(measures=[REV], top_per_group=TopPerGroup(dimension=1, n=1)),
    "each month's first with a share": dict(
        measures=[REV, derived("share", "비중")], top_per_group=TopPerGroup(dimension=0, n=1)
    ),
    "top two": dict(measures=[REV], top=Top(n=2)),
    "lowest two": dict(measures=[REV, derived("share", "비중")], top=Top(n=2, lowest=True)),
    "compared": dict(
        measures=[REV, derived("running_total", "누적")],
        compare=[MeasureCompare(measure=0, op=">", value=15)],
    ),
}
LOOKBACKS = {
    "previous": derived("previous", "직전"),
    "change rate": derived("change_rate", "증감"),
    "moving average": derived("moving_average", "이동", periods=3),
}


@pytest.mark.parametrize("fill", [True, False])
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("lookback", LOOKBACKS)
def test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was(shape, lookback, fill):
    extra = dict(SHAPES[shape])
    measures = extra.pop("measures")
    # Filled, every month of the question a row, an empty one too; else the months of rows.
    alone = spec(measures, [by("month", fill=fill), COUNTRY], **extra)
    beside = alone.model_copy(update={"measures": [*measures, LOOKBACKS[lookback]]})
    without = sorted(row[:-1] for row in run(SHOPPED, beside, AROUND))
    assert without == sorted(run(SHOPPED, alone, AROUND))


# Orders placed and shipped on different days: placed in July (200) and August (320),
# shipped in July (1) and September (2).
ORDERS = table(
    "x.orders",
    [
        column("ordered_on", "date", "time"),
        column("shipped_on", "date", "time"),
        column("amt", "double", "measure"),
    ],
)
VISITS = table("x.visits", [column("day", "date", "time"), column("guid", "string", "identifier")])
ORDERED = MetricKnowledge(
    id="x.orders.ordered",
    name="ordered",
    label="주문액",
    table="x.orders",
    aggregation="sum",
    target_column="amt",
    time_column="ordered_on",
)
SHIPPED = MetricKnowledge(
    id="x.orders.shipped",
    name="shipped",
    label="출고",
    table="x.orders",
    aggregation="count",
    target_column=None,
    time_column="shipped_on",
)
TRADE = snapshot([ORDERS, SALES, VISITS], metrics=[ORDERED, SHIPPED, REVENUE])
TRADE_ROWS = {
    "x.orders": [
        (date(2026, 7, 2), date(2026, 7, 4), 40.0),
        (date(2026, 7, 28), date(2026, 9, 1), 160.0),
        (date(2026, 8, 3), date(2026, 9, 10), 320.0),
    ],
    "x.sales": [sale(date(2026, 1, 5), "KR", 10.0), sale(date(2026, 2, 5), "KR", 20.0)],
    "x.visits": [(date(2026, 1, 9), "u1")],
}
PLACED = Dimension(table="x.orders", column="ordered_on", label="월", time_grain="month")
JUL_SEP = Period(start=date(2026, 7, 1), end=date(2026, 9, 30))


@pytest.mark.parametrize("lookback", [False, True])
def test_a_month_of_no_rows_the_data_covers_is_0_with_a_lookback_or_without(lookback):
    two = [
        Measure(metric="x.orders.ordered", label="주문액"),
        Measure(metric="x.orders.shipped", label="출고"),
    ]
    back = [derived("previous", "직전")] if lookback else []
    # Nothing was placed in September, while the orders were shipped then.
    split = run(TRADE, spec([*two, *back], [PLACED], JUL_SEP), TRADE_ROWS)
    assert [(str(row[0])[:10], *row[1:3]) for row in split] == [
        ("2026-07-01", 200.0, 1),
        ("2026-08-01", 320.0, 0),
        ("2026-09-01", 0.0, 2),
    ]
    # Two tables' figures: no visit in February is none.
    visits = Measure(table="x.visits", aggregation="count", label="방문")
    met = run(TRADE, spec([REV, visits, *back], [by("month")]), TRADE_ROWS)
    assert [(str(row[0])[:10], *row[1:3]) for row in met] == [
        ("2026-01-01", 10.0, 1),
        ("2026-02-01", 20.0, 0),
    ]


def test_a_month_after_the_newest_day_the_data_holds_is_empty_not_0():
    held = snapshot([SALES.model_copy(update={"newest_date": "2026-02-10"})], metrics=[REVENUE])
    rows = {"x.sales": [sale(date(2026, 1, 5), "KR", 10.0)]}
    jan_mar = Period(start=date(2026, 1, 1), end=date(2026, 3, 31))
    filled = spec([REV, derived("previous", "직전")], [by("month", fill=True)], jan_mar)
    # February holds the newest day: it is covered, and had no sales.
    assert run(held, filled, rows) == [
        (date(2026, 1, 1), 10.0, 0.0),
        (date(2026, 2, 1), 0.0, 10.0),
        (date(2026, 3, 1), None, 0.0),
    ]
    said = texts(compiled(held, filled).notes)
    assert any("2026-02-10" in n and "빈칸" in n for n in said)


def test_a_lookback_adds_no_row_to_the_months_of_the_period_filled_or_not():
    rows = {"x.sales": [sale(date(2025, 12, 5), "KR", 5.0), sale(date(2026, 1, 5), "KR", 10.0)]}
    jan_mar = Period(start=date(2026, 1, 1), end=date(2026, 3, 31))
    # The lookback's December is read for January's previous and is no row of its own,
    # filled or not. Unasked, the months of rows alone (empty.zero, 2026-12-08 user
    # ruling); filled, each month of the period (§2.3).
    asked = spec([REV, derived("previous", "직전")], [by("month")], jan_mar)
    assert run(SHOPPED, asked, rows) == [(date(2026, 1, 1), 10.0, 5.0)]
    filled = spec([REV, derived("previous", "직전")], [by("month", fill=True)], jan_mar)
    assert run(SHOPPED, filled, rows) == [
        (date(2026, 1, 1), 10.0, 5.0),
        (date(2026, 2, 1), 0.0, 10.0),
        (date(2026, 3, 1), 0.0, 0.0),
    ]


@pytest.mark.parametrize("lookback", [False, True])
def test_each_table_s_months_after_its_own_newest_day_are_empty_beside_another_s(lookback):
    # The sales are held to the question's end, the visits only to 2/10.
    held = snapshot(
        [
            SALES.model_copy(update={"newest_date": "2026-03-31"}),
            VISITS.model_copy(update={"newest_date": "2026-02-10"}),
        ],
        metrics=[REVENUE],
    )
    rows = {
        "x.sales": [sale(date(2026, m, 5), "KR", 10.0 * m) for m in (1, 2, 3)],
        "x.visits": [(date(2026, 1, 9), "u1")],
    }
    visits = Measure(table="x.visits", aggregation="count", label="방문")
    back = [Measure(label="직전", derive=Derived(op="previous", of=1))] if lookback else []
    jan_mar = Period(start=date(2026, 1, 1), end=date(2026, 3, 31))
    asked = spec([REV, visits, *back], [by("month")], jan_mar)
    # February, of no visit, holds the visits' newest day: 0. March is after it: empty.
    found = run(held, asked, rows)
    assert [(str(row[0])[:10], *row[1:3]) for row in found] == [
        ("2026-01-01", 10.0, 1),
        ("2026-02-01", 20.0, 0),
        ("2026-03-01", 30.0, None),
    ]
    if lookback:
        assert [row[3] for row in found] == [0, 1, 0]
    said = [n for n in compiled(held, asked).notes if n.code == "empty.after_newest"]
    assert [n.text for n in said] == [
        "visits의 데이터는 2026-02-10까지라, 그 뒤 기간의 값은 0이 아니라 빈칸입니다."
    ]


# A daily snapshot whose key is verified: a user is one row on each day, not one row.
DAILY = DAILY_USERS.model_copy(update={"key_columns": ["base_dt", "guid"], "key_verified": True})
TAKEN = snapshot([DAILY])
THREE_DAYS = Period(start=date(2026, 7, 1), end=date(2026, 7, 3))
# u1 is VIP on 7/1 and 7/2 and NEW on 7/3; u3 joins on 7/3.
MOVED = {
    "dw.daily_users": [
        ("2026-07-01", "u1", date(2026, 6, 20), "VIP"),
        ("2026-07-01", "u2", date(2026, 6, 20), "VIP"),
        ("2026-07-02", "u1", date(2026, 6, 20), "VIP"),
        ("2026-07-02", "u2", date(2026, 6, 20), "VIP"),
        ("2026-07-03", "u1", date(2026, 6, 20), "NEW"),
        ("2026-07-03", "u2", date(2026, 6, 20), "VIP"),
        ("2026-07-03", "u3", date(2026, 7, 3), "NEW"),
    ]
}
USERS = Measure(table="dw.daily_users", column="guid", aggregation="count_distinct", label="유저")
ROWS = Measure(table="dw.daily_users", aggregation="count", label="유저 수")
DAY = Dimension(table="dw.daily_users", column="base_dt", label="일", time_grain="day")
WEEK = Dimension(table="dw.daily_users", column="base_dt", label="주", time_grain="week")
GRADE = Dimension(table="dw.daily_users", column="grade", label="등급")


def taken(measures, dimensions, period=THREE_DAYS) -> QuerySpec:
    return QuerySpec(answerable=True, measures=measures, dimensions=dimensions, period=period)


@pytest.mark.parametrize(
    "asked",
    [
        # Users so far are 2, 2, 3; each day's users added up are 2, 4, 7.
        taken([USERS, derived("running_total", "누적")], [DAY]),
        # Each day's users are a stock: added up, the same users again every day.
        taken([ROWS, derived("running_total", "누적")], [DAY]),
        # u1 is a VIP and a NEW user of the three days: the grades hold 4 of 3 users.
        taken([USERS, derived("share", "비중")], [GRADE]),
        # A week's users are of its days: a user who changed grade is in both.
        taken([USERS, derived("share", "비중", within=0)], [WEEK, GRADE]),
        # Of all days together, each day's users counted again.
        taken([ROWS, derived("share", "비중")], [DAY, GRADE]),
        taken([ROWS, derived("share", "비중", within=1)], [DAY, GRADE]),
    ],
)
def test_a_snapshot_s_users_are_not_added_up_across_its_days(asked):
    with pytest.raises(PlanRefusal) as refused:
        compiled(TAKEN, asked)
    assert refused.value.code == "derive.snapshot_days"


def test_a_snapshot_s_share_refused_across_days_says_the_two_ways_to_ask_it():
    asked = taken([USERS, derived("share", "비중")], [GRADE])
    with pytest.raises(PlanRefusal) as refused:
        compiled(TAKEN, asked)
    said = str(refused.value)
    assert "(1) 기간의 마지막 날(2026-07-03) 하루로" in said and "등급별 비중" in said
    assert "(2) base_dt을(를) 일 단위 기준으로도 넣어" in said
    # Asked either way, it is answered: the grades of the last day, or of each day.
    last = asked.model_copy(update={"period": Period(start=date(2026, 7, 3), end=date(2026, 7, 3))})
    assert sorted(run(TAKEN, last, MOVED)) == [("NEW", 2, 0.666667), ("VIP", 1, 0.333333)]
    daily = taken([USERS, derived("share", "비중", within=0)], [every_bucket(DAY), GRADE])
    assert len(run(TAKEN, daily, MOVED)) == 6


def test_a_snapshot_s_users_of_one_day_add_up_across_its_groups():
    # The newest day (7/3): u2 is a VIP, u1 and u3 are NEW.
    newest = taken([USERS, derived("share", "비중")], [GRADE], period=None)
    assert sorted(run(TAKEN, newest, MOVED)) == [("NEW", 2, 0.666667), ("VIP", 1, 0.333333)]
    # The rows of the period's last day, 7/3.
    last = taken([ROWS, derived("share", "비중")], [GRADE])
    assert sorted(run(TAKEN, last, MOVED)) == [("NEW", 2, 0.666667), ("VIP", 1, 0.333333)]
    # Each day's users, shared within the day. Asked to fill, every group is on every day of
    # the period (§2.3): NEW, of no user on 7/1 and 7/2, has 0 of them there.
    daily = taken([USERS, derived("share", "비중", within=0)], [every_bucket(DAY), GRADE])
    assert sorted(run(TAKEN, daily, MOVED)) == [
        (date(2026, 7, 1), "NEW", 0, 0.0),
        (date(2026, 7, 1), "VIP", 2, 1.0),
        (date(2026, 7, 2), "NEW", 0, 0.0),
        (date(2026, 7, 2), "VIP", 2, 1.0),
        (date(2026, 7, 3), "NEW", 2, 0.666667),
        (date(2026, 7, 3), "VIP", 1, 0.333333),
    ]


# Taken on 6/29, 7/1 and 7/3 only: 6/30 and 7/2 have no snapshot.
GAPPED = {
    "dw.daily_users": [
        ("2026-06-29", "u1", date(2026, 6, 20), "VIP"),
        ("2026-07-01", "u1", date(2026, 6, 20), "VIP"),
        ("2026-07-01", "u2", date(2026, 6, 20), "VIP"),
        ("2026-07-03", "u1", date(2026, 6, 20), "NEW"),
        ("2026-07-03", "u2", date(2026, 6, 20), "NEW"),
        ("2026-07-03", "u3", date(2026, 7, 3), "NEW"),
    ]
}
VIP = Condition(table="dw.daily_users", column="grade", op="=", value="VIP")


def test_a_day_a_snapshot_was_not_taken_is_empty_and_so_is_what_reads_it():
    by_day = DAY.model_copy(update={"fill": True})
    asked = taken(
        [ROWS, derived("previous", "직전"), derived("moving_average", "이동", periods=2)], [by_day]
    )
    # 7/1's day before has no snapshot; 7/2 has none; 7/3's day before is 7/2.
    assert run(TAKEN, asked, GAPPED) == [
        (date(2026, 7, 1), 2, None, None),
        (date(2026, 7, 2), None, 2, None),
        (date(2026, 7, 3), 3, None, None),
    ]
    # Said from the days the snapshot was taken, of the four read from 6/30.
    said = [n.text for n in answered(TAKEN, asked, GAPPED).notes if n.code.startswith("empty.")]
    assert said == [
        "이동: daily_users은(는) 날마다 찍은 스냅샷인데 2026-06-30~2026-07-03의 4일 중 "
        "스냅샷이 있는 것은 2일뿐이라 2일 이동 평균을 낼 수 없습니다. 날짜별 값이나 더 짧은 "
        "창으로 물어 보세요."
    ]
    # A day taken with none of the rows asked for is 0: 7/3 has no VIP.
    vips = asked.model_copy(update={"filters": [VIP]})
    assert run(TAKEN, vips, GAPPED) == [
        (date(2026, 7, 1), 2, None, None),
        (date(2026, 7, 2), None, 2, None),
        (date(2026, 7, 3), 0, None, None),
    ]


def _taken_on(*days):
    return {"dw.daily_users": [(d, "u1", date(2026, 6, 20), "VIP") for d in days]}


def test_a_snapshot_s_moving_average_of_no_whole_window_says_how_many_days_it_was_taken():
    averaged = taken([ROWS, derived("moving_average", "이동", periods=2)], [every_bucket(DAY)])
    said = answered(TAKEN, averaged, GAPPED)
    # Read from 6/30 for 7/1's window: of its four days, 7/1 and 7/3 were taken. 7/2, a
    # day of the period no snapshot was taken on, is a row of no value asked to fill (§2.3).
    assert said.rows == [
        ["2026-07-01", "2", None],
        ["2026-07-02", None, None],
        ["2026-07-03", "3", None],
    ]
    assert len(said.columns) == 3
    [empty] = [n for n in said.notes if n.code.startswith("empty.")]
    assert empty.text == (
        "이동: daily_users은(는) 날마다 찍은 스냅샷인데 2026-06-30~2026-07-03의 4일 중 "
        "스냅샷이 있는 것은 2일뿐이라 2일 이동 평균을 낼 수 없습니다. 날짜별 값이나 더 짧은 "
        "창으로 물어 보세요."
    )
    # A window of days all taken has its average: the days are said, not that none can be.
    some = answered(TAKEN, averaged, _taken_on("2026-06-30", "2026-07-01", "2026-07-03"))
    assert some.rows == [
        ["2026-07-01", "1", "1.0"],
        ["2026-07-02", None, None],
        ["2026-07-03", "1", None],
    ]
    [empty] = [n for n in some.notes if n.code.startswith("empty.")]
    assert empty.text == (
        "daily_users은(는) 날마다 찍은 스냅샷인데 2026-06-30~2026-07-03의 4일 중 스냅샷이 "
        "있는 것은 3일입니다. 스냅샷이 없는 기간의 값은 0이 아니라 빈칸이고, 그 기간을 읽는 "
        "값(직전 값, 이동 평균)도 빈칸입니다."
    )


def test_a_snapshot_taken_on_every_day_read_says_nothing_of_days_without_one():
    every = _taken_on("2026-06-30", "2026-07-01", "2026-07-02", "2026-07-03")
    for asked in (
        taken([ROWS, derived("moving_average", "이동", periods=2)], [DAY]),
        taken([ROWS, derived("previous", "직전")], [DAY]),
    ):
        said = answered(TAKEN, asked, every)
        assert len(said.rows) == 3 and None not in said.rows[-1]
        assert not [n for n in said.notes if n.code.startswith("empty.")]


# CN, DE, FR and GB have sales only in December, read back for January's previous.
LEFT = {
    "x.sales": [
        *AROUND["x.sales"],
        sale(date(2025, 12, 9), "DE", 1.0),
        sale(date(2025, 12, 9), "FR", 1.0),
        sale(date(2025, 12, 9), "GB", 1.0),
    ]
}


def test_groups_of_the_lookback_alone_are_left_out_and_named():
    asked = spec([REV, derived("previous", "직전")], [by("month", fill=True), COUNTRY])
    said = answered(SHOPPED, asked, LEFT)
    # The rows are the question's groups', as without the lookback's groups: each has
    # every month of the period asked to fill (§2.3), US's empty January a row of 0.
    assert sorted(said.rows) == [
        ["2026-01-01", "JP", "50.0", "0.0"],
        ["2026-01-01", "KR", "10.0", "1000.0"],
        ["2026-01-01", "US", "0.0", "0.0"],
        ["2026-02-01", "JP", "20.0", "50.0"],
        ["2026-02-01", "KR", "30.0", "10.0"],
        ["2026-02-01", "US", "5.0", "0.0"],
    ]
    assert len(said.columns) == 4
    [left] = [n.text for n in said.notes if n.code.startswith("groups.lookback_only")]
    assert left == (
        "CN, DE, FR 등 4개 그룹은 질문 기간에 행이 없어 뺐습니다. "
        "기간을 2025-12-01부터로 잡으면 보입니다."
    )
    few = answered(SHOPPED, asked, AROUND)
    [left] = [n.text for n in few.notes if n.code.startswith("groups.lookback_only")]
    assert left.startswith("CN은(는) 질문 기간에 행이 없어 뺐습니다.")
    none = answered(SHOPPED, asked, MONTHS)
    assert not [n for n in none.notes if n.code.startswith("groups.lookback_only")]


def test_the_columns_carried_after_the_answers_own_take_their_types_off_with_them():
    asked = spec([REV, derived("previous", "직전")], [by("month"), COUNTRY])
    on_rows = on_duck(SHOPPED, LEFT)
    told: list[tuple[str, ...]] = []

    def run_sql(table: str, sql: str, *checked: str):
        found = on_rows(table, sql, *checked)
        told.append(tuple(f"t{i}" for i in range(len(found.rows[0]))))
        return replace(found, types=told[-1])

    today = date(2026, 9, 27)
    asked, question = stated(asked)
    said = answer(
        question,
        SHOPPED,
        client=FakeModel(asked.model_dump(mode="json")),
        model_id="m",
        run_sql=run_sql,
        today=today,
    )
    assert any(n.code.startswith("groups.lookback_only") for n in said.notes)
    # The SQL returned the groups only the lookback holds after the answer's own columns:
    # their types go with them, and each shown column keeps its own.
    assert len(told[0]) > len(said.columns) == 4
    assert said.column_types == list(told[0][:4])


def answered(knowledge, asked: QuerySpec, rows):
    asked, question = stated(asked)
    return answer(
        question,
        knowledge,
        client=FakeModel(asked.model_dump(mode="json")),
        model_id="m",
        run_sql=on_duck(knowledge, rows),
        today=date(2026, 9, 27),
    )


def cut(said) -> list[str]:
    return [n.code for n in said.notes if n.code.startswith("answer.truncated")]


def test_a_series_longer_than_an_answer_keeps_its_newest_periods():
    days = [date(2023, 1, 1) + timedelta(days=i) for i in range(ROWS_SHOWN + 100)]
    rows = {"x.sales": [sale(day, "KR", 1.0) for day in days]}
    said = answered(SHOPPED, spec([REV], [by("day")], period=None), rows)
    assert len(said.rows) == ROWS_SHOWN
    assert (said.rows[0][0], said.rows[-1][0]) == (str(days[100]), str(days[-1]))
    # A calendar asked for from the first row to the last fills three years; the newest
    # days stay.
    rows = {"x.sales": [sale(date(2023, 1, 1), "KR", 1.0), sale(date(2026, 1, 1), "KR", 2.0)]}
    asked = spec([REV, derived("previous", "직전")], [by("day", fill=True)], period=None)
    said = answered(SHOPPED, asked, rows)
    assert (len(said.rows), said.rows[-1]) == (ROWS_SHOWN, ["2026-01-01", "2.0", "0.0"])


def test_a_series_reads_its_rows_of_no_date_last():
    rows = {"x.sales": [sale(day, "KR", 1.0) for day in (date(2026, 1, 2), None, date(2026, 1, 1))]}
    found = run(SHOPPED, spec([REV], [by("day")], period=None), rows)
    assert [row[0] for row in found] == [date(2026, 1, 1), date(2026, 1, 2), None]


def test_an_answer_of_as_many_rows_as_it_shows_is_not_cut():
    days = [date(2023, 1, 1) + timedelta(days=i) for i in range(ROWS_SHOWN)]
    series = answered(
        SHOPPED,
        spec([REV], [by("day")], period=None),
        {"x.sales": [sale(day, "KR", 1.0) for day in days]},
    )
    assert (len(series.rows), series.rows[0][0], cut(series)) == (ROWS_SHOWN, "2023-01-01", [])
    countries = [f"C{i:04d}" for i in range(ROWS_SHOWN)]
    groups = answered(
        SHOPPED,
        spec([REV], [COUNTRY], period=None),
        {"x.sales": [sale(date(2026, 1, 1), c, float(i)) for i, c in enumerate(countries)]},
    )
    assert (len(groups.rows), cut(groups)) == (ROWS_SHOWN, [])


def test_an_answer_one_row_longer_than_it_shows_is_cut_and_says_so():
    days = [date(2023, 1, 1) + timedelta(days=i) for i in range(ROWS_SHOWN + 1)]
    series = answered(
        SHOPPED,
        spec([REV], [by("day")], period=None),
        {"x.sales": [sale(day, "KR", 1.0) for day in days]},
    )
    # The oldest day is the one cut: the newest stay, read in time order.
    assert (len(series.rows), series.rows[0][0], series.rows[-1][0]) == (
        ROWS_SHOWN,
        str(days[1]),
        str(days[-1]),
    )
    assert cut(series) == ["answer.truncated_newest"]
    assert any(f"가장 최근 {ROWS_SHOWN}행" in n for n in texts(series.notes))
    countries = [f"C{i:04d}" for i in range(ROWS_SHOWN + 1)]
    groups = answered(
        SHOPPED,
        spec([REV], [COUNTRY], period=None),
        {"x.sales": [sale(date(2026, 1, 1), c, float(i)) for i, c in enumerate(countries)]},
    )
    # By rank: the lowest one is cut.
    assert (len(groups.rows), groups.rows[-1][0], cut(groups)) == (
        ROWS_SHOWN,
        "C0001",
        ["answer.truncated"],
    )


def test_the_first_n_asked_are_not_said_to_be_cut():
    rows = {"x.sales": [sale(date(2026, 1, 1), c, 1.0) for c in ("KR", "JP", "US")]}
    said = answered(SHOPPED, spec([REV], [COUNTRY], period=None, top=Top(n=2)), rows)
    assert (len(said.rows), cut(said)) == (2, [])


def test_a_moving_average_is_of_as_many_periods_as_it_says_or_none():
    rows = {
        "x.sales": [
            sale(date(2026, 2, 5), "KR", 60.0, score=6.0),
            sale(date(2026, 3, 5), "KR", 30.0, score=2.0),
            sale(date(2026, 5, 5), "KR", 90.0, score=10.0),
        ]
    }
    three = derived("moving_average", "이동", periods=3)
    # Without a period the calendar is the months the data covers (§2.3): February and
    # March have fewer than three months up to them, and no three-month average. April,
    # of no rows, is a month of 0 asked to fill; unasked, no row, May's window reading it.
    whole = run(SHOPPED, spec([REV, three], [by("month", fill=True)], period=None), rows)
    assert whole == [
        (date(2026, 2, 1), 60.0, None),
        (date(2026, 3, 1), 30.0, None),
        (date(2026, 4, 1), 0.0, 30.0),
        (date(2026, 5, 1), 90.0, 40.0),
    ]
    unasked = run(SHOPPED, spec([REV, three], [by("month")], period=None), rows)
    assert unasked == [whole[0], whole[1], whole[3]]
    # With one, the calendar reads the months before it: an empty month is a month of 0.
    march = Period(start=date(2026, 3, 1), end=date(2026, 5, 31))
    assert run(SHOPPED, spec([REV, three], [by("month", fill=True)], march), rows) == [
        (date(2026, 3, 1), 30.0, 30.0),
        (date(2026, 4, 1), 0.0, 30.0),
        (date(2026, 5, 1), 90.0, 40.0),
    ]
    # An average's empty month is not 0 but NULL, and a window holding it is NULL (§2.3):
    # March's reaches January, before the data; April's and May's hold April.
    scores = run(SHOPPED, spec([AVERAGE, three], [by("month", fill=True)], march), rows)
    assert scores == [
        (date(2026, 3, 1), 2.0, None),
        (date(2026, 4, 1), None, None),
        (date(2026, 5, 1), 10.0, None),
    ]


# Sales measured from 2/10; visits never measured, so the calendar is the rows' (§2.3).
SALES_AND_VISITS = snapshot(
    [SALES.model_copy(update={"earliest_date": "2026-02-10", "newest_date": "2026-04-20"}), VISITS],
    metrics=[REVENUE],
)


def test_a_figure_read_back_from_the_rows_first_month_reads_the_month_its_data_covers():
    """§2.3 rule 3: the month before a calendar of the rows is read back too. Its sales
    data covers February (from 2/10), of no sale: 0; the visits' first day is not known,
    so the month before their rows is not either (oracle seeds 4398, 9459)."""
    visits = Measure(table="x.visits", aggregation="count", label="방문")
    asked = spec(
        [
            REV,
            visits,
            derived("previous", "직전 매출"),
            Measure(label="직전 방문", derive=Derived(op="previous", of=1)),
        ],
        [by("month")],
        period=None,
    )
    rows = {
        "x.sales": [sale(date(2026, 3, 5), "KR", 30.0), sale(date(2026, 4, 3), "KR", 50.0)],
        "x.visits": [(date(2026, 4, 9), "u1")],
    }
    assert run(SALES_AND_VISITS, asked, rows) == [
        (date(2026, 3, 1), 30.0, 0, 0.0, None),
        (date(2026, 4, 1), 50.0, 1, 30.0, 0),
    ]


def test_rows_of_no_date_stay_a_group_of_their_own_when_the_rows_first_is_read_back_from():
    """The periods laid before the rows' first, to be read back, are cut away at the rows'
    first date, but not the group of rows of no date with them: it is no period read back,
    and stays (after the dated ones)."""
    visits = Measure(table="x.visits", aggregation="count", label="방문")
    asked = spec(
        [visits, Measure(label="직전 방문", derive=Derived(op="previous", of=0))],
        [Dimension(table="x.visits", column="day", label="월", time_grain="month")],
        period=None,
    )
    rows = {
        "x.sales": [],
        "x.visits": [(date(2026, 3, 9), "u1"), (date(2026, 4, 9), "u2"), (None, "u3")],
    }
    got = run(SALES_AND_VISITS, asked, rows)
    assert [r for r in got if r[0] is None] == [(None, 1, None)]
    assert [r for r in got if r[0] is not None] == [
        (date(2026, 3, 1), 1, None),
        (date(2026, 4, 1), 1, 1),
    ]
