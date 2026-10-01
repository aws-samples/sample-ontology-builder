"""A question over an inner one through the plan compiler (COMPILER-DESIGN.md §2.3 정의 표
`over.inner`): the inner query's rows, counted again."""

import sys
from datetime import date
from pathlib import Path

from knoria_core.query.plan import compile_plan
from knoria_core.query.plan.nodes import InnerRows, walk
from knoria_core.query.spec import Condition, Dimension, InnerQuery, Measure, Period, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import PAY_DAYS, PAY_ROWS, PAYING, _plain, _ran, loaded

PER_PAYER = InnerQuery(
    measures=[Measure(table="dw.pay", column="amt", aggregation="sum", label="결제액")],
    dimensions=[
        Dimension(table="dw.pay", column="guid", label="결제자"),
        Dimension(table="dw.pay", column="platform", label="플랫폼"),
    ],
    period=PAY_DAYS,
)


def answer(spec):
    c = compile_plan(PAYING, spec, today_is=date(2026, 9, 27))
    return [tuple(_plain(v) for v in r) for r in _ran(loaded(PAYING, PAY_ROWS), c.sql)], c


def test_the_inner_rows_are_counted_again_by_their_own_columns():
    # u1: aos 100, ios 100; u2: ios 100. By platform: aos one row, ios two.
    rows, c = answer(
        QuerySpec(
            answerable=True,
            over=PER_PAYER,
            measures=[Measure(table="over", aggregation="count", label="행")],
            dimensions=[Dimension(table="over", column="d1", label="플랫폼")],
        )
    )
    assert sorted(rows) == [("aos", 1), ("ios", 2)]
    assert [n for n in walk(c.plan) if isinstance(n, InnerRows)]
    assert "over.twice" in [n.code for n in c.notes]
    # A line on the inner figure: the rows of more than 100 are none.
    rows, _ = answer(
        QuerySpec(
            answerable=True,
            over=PER_PAYER,
            measures=[Measure(table="over", aggregation="count", label="행")],
            filters=[Condition(table="over", column="m0", op=">", value="100")],
        )
    )
    assert rows == [(0,)]


def test_the_period_is_the_inner_query_s():
    one_day = PER_PAYER.model_copy(
        update={"period": Period(start=date(2026, 7, 3), end=date(2026, 7, 3))}
    )
    rows, c = answer(
        QuerySpec(
            answerable=True,
            over=one_day,
            measures=[Measure(table="over", column="m0", aggregation="sum", label="합")],
        )
    )
    assert rows == [(100.0,)]
    assert any(n.code == "period.range" for n in c.head)


def test_an_inner_time_bucket_is_said_of_the_inner_query_s_breakdown():
    """The inner query's time bucket is its own breakdown (d1), not the outer one's: the
    notes read it there (it was read in the outer breakdowns, of none: a crash)."""
    per_day = PER_PAYER.model_copy(
        update={
            "dimensions": [
                Dimension(table="dw.pay", column="guid", label="결제자"),
                Dimension(table="dw.pay", column="paid_on", label="일", time_grain="day"),
            ]
        }
    )
    # Days paid on, per payer: u1 two (7/1, 7/3), u2 one; their sum of amounts is 300.
    rows, _ = answer(
        QuerySpec(
            answerable=True,
            over=per_day,
            measures=[
                Measure(table="over", aggregation="count", label="행"),
                Measure(table="over", aggregation="sum", column="m0", label="합"),
            ],
        )
    )
    assert rows == [(3, 300.0)]
