"""Figures read along time beside the others, run on rows: what a lookback reads before
the question's start stays with the figures that read it.
"""

import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.knowledge.model import MetricKnowledge
from knoria_core.query.spec import (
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
from test_query_semantics import column, run, snapshot, table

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


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("lookback", LOOKBACKS)
def test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was(shape, lookback):
    extra = dict(SHAPES[shape])
    measures = extra.pop("measures")
    # The calendar alone: every month of the question a row, an empty one too.
    alone = spec(measures, [by("month", fill=True), COUNTRY], **extra)
    beside = alone.model_copy(update={"measures": [*measures, LOOKBACKS[lookback]]})
    without = sorted(row[:-1] for row in run(SHOPPED, beside, AROUND))
    assert without == sorted(run(SHOPPED, alone, AROUND))


def test_a_moving_average_is_of_as_many_periods_as_it_says_or_none():
    rows = {
        "x.sales": [
            sale(date(2026, 2, 5), "KR", 60.0, score=6.0),
            sale(date(2026, 3, 5), "KR", 30.0, score=2.0),
            sale(date(2026, 5, 5), "KR", 90.0, score=10.0),
        ]
    }
    three = derived("moving_average", "이동", periods=3)
    # Without a period the calendar starts with the rows: February and March have fewer
    # than three months up to them, and no three-month average.
    whole = run(SHOPPED, spec([REV, three], [by("month")], period=None), rows)
    assert whole == [
        (date(2026, 2, 1), 60.0, None),
        (date(2026, 3, 1), 30.0, None),
        (date(2026, 4, 1), 0.0, 30.0),
        (date(2026, 5, 1), 90.0, 40.0),
    ]
    # With one, the calendar reads the months before it: an empty month is a month of 0.
    march = Period(start=date(2026, 3, 1), end=date(2026, 5, 31))
    assert run(SHOPPED, spec([REV, three], [by("month")], march), rows) == [
        (date(2026, 3, 1), 30.0, 30.0),
        (date(2026, 4, 1), 0.0, 30.0),
        (date(2026, 5, 1), 90.0, 40.0),
    ]
    # An average's empty month is not 0: the average is of the months that have one.
    scores = run(SHOPPED, spec([AVERAGE, three], [by("month")], march), rows)
    assert scores == [
        (date(2026, 3, 1), 2.0, 4.0),
        (date(2026, 4, 1), None, 4.0),
        (date(2026, 5, 1), 10.0, 6.0),
    ]
