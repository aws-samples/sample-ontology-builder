"""A question over an inner one through the plan compiler (COMPILER-DESIGN.md §2.3 정의 표
`over.inner`): the inner query's rows, counted again."""

import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.query.plan import PlanRefusal, compile_plan
from knoria_core.query.plan.nodes import InnerRows, walk
from knoria_core.query.spec import (
    Condition,
    Derived,
    Dimension,
    InnerQuery,
    Measure,
    Period,
    QuerySpec,
)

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
    assert any(n.code == "period.range" for n in c.basis)


def test_an_inner_time_bucket_is_said_of_the_inner_query_s_breakdown():
    """The inner query's time bucket is its own breakdown (d1), not the outer one's: the
    notes read it there (it was read in the outer breakdowns, of none: a crash). It walks
    the calendar for each payer (Q1, D9 by over.inner): a day a payer paid nothing is a
    row of the inner query, its sum 0."""
    per_day = PER_PAYER.model_copy(
        update={
            "dimensions": [
                Dimension(table="dw.pay", column="guid", label="결제자"),
                Dimension(table="dw.pay", column="paid_on", label="일", time_grain="day"),
            ]
        }
    )
    # The days 7/1 to 7/3 for each of the two payers (u1 paid on two, u2 on one): six
    # rows; their sum of amounts is 300.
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
    assert rows == [(6, 300.0)]


def test_an_outer_time_bucket_of_an_inner_value_is_a_breakdown_with_no_calendar():
    """(e5's ruling Q2, D9's own-time rule) Payers by the day of their last payment: the
    bucket is of a value of the inner rows, not any figure's own time, so it groups those
    rows like bins and walks no calendar: no day of 0 between or around them. Phase 1
    reads it the same way."""
    from knoria_core.query.compiler import compile_spec

    last_day = InnerQuery(
        measures=[
            Measure(table="dw.pay", column="paid_on", aggregation="max", label="마지막 결제일")
        ],
        dimensions=[Dimension(table="dw.pay", column="guid", label="결제자")],
        period=PAY_DAYS,
    )
    spec = QuerySpec(
        answerable=True,
        over=last_day,
        measures=[Measure(table="over", aggregation="count", label="결제자 수")],
        dimensions=[Dimension(table="over", column="m0", label="마지막 결제일", time_grain="day")],
    )
    # u2 last paid on 7/1, u1 on 7/3; 7/2 is no one's last day, and no row of 0.
    rows, _ = answer(spec)
    assert sorted(rows) == [(date(2026, 7, 1), 1), (date(2026, 7, 3), 1)]
    phase1 = compile_spec(PAYING, spec)
    got = [tuple(_plain(v) for v in r) for r in _ran(loaded(PAYING, PAY_ROWS), phase1.sql)]
    assert sorted(got) == [(date(2026, 7, 1), 1), (date(2026, 7, 3), 1)]


def test_a_figure_of_two_outer_ones_by_a_bucket_of_an_inner_value_walks_no_calendar_either():
    """Oracle 7994 (2026-10-05): with a figure of two outer ones beside them, the outer
    counts by the month of an inner date walked a calendar on both compilers, a row of 0
    for a day no inner row was of. An inner query's result has no dated columns (D9): the
    bucket groups its rows, as without the figure."""
    from knoria_core.query.compiler import compile_spec
    from knoria_core.query.spec import Derived

    last_day = InnerQuery(
        measures=[
            Measure(table="dw.pay", column="paid_on", aggregation="max", label="마지막 결제일")
        ],
        dimensions=[Dimension(table="dw.pay", column="guid", label="결제자")],
        period=PAY_DAYS,
    )
    spec = QuerySpec(
        answerable=True,
        over=last_day,
        measures=[
            Measure(
                table="over",
                aggregation="count",
                label="7/2 뒤",
                filters=[Condition(table="over", column="m0", op=">", value="2026-07-02")],
            ),
            Measure(table="over", aggregation="count", label="전체"),
            Measure(label="비율", derive=Derived(op="ratio", of=0, other=1)),
        ],
        dimensions=[Dimension(table="over", column="m0", label="마지막 결제일", time_grain="day")],
    )
    want = [(date(2026, 7, 1), 0, 1, 0.0), (date(2026, 7, 3), 1, 1, 1.0)]
    rows, _ = answer(spec)
    assert sorted(rows) == want
    phase1 = compile_spec(PAYING, spec)
    got = [tuple(_plain(v) for v in r) for r in _ran(loaded(PAYING, PAY_ROWS), phase1.sql)]
    assert sorted(got) == want


def test_a_ratio_of_two_outer_counts_over_an_inner_query_answers_as_phase_1_and_the_definition():
    """over step 1 (b1, 2026-10-03; the repeat buyers' shape, 15 stored specs): the share
    of the inner rows whose figure is at least k was plan.unplanned while phase 1 answered.
    A figure of two outer ones in a group is planned as a table's (D20), with the
    interpreter's own definition beside it; one read along time stays unplanned."""
    from oracle.engine import differ
    from oracle.generator import RandomChooser, over_example

    from knoria_core.query.plan import PlanRefusal
    from knoria_core.query.plan.shadow import shapes_of
    from knoria_core.query.spec import Derived

    # The first draw of the shape: a figure of two outer ones, by a group (the draws move
    # as the generator grows, so the seed is searched, not fixed).
    ex = next(
        e
        for e in (over_example(RandomChooser(seed)) for seed in range(500))
        if any(m.derive for m in e.spec.measures) and e.spec.dimensions
    )
    for compiler in ("phase1", "plan"):
        assert differ(ex.world.snapshot, ex.spec, ex.world.rows, compiler).kind == "match"
    planned = compile_plan(ex.world.snapshot, ex.spec, today_is=date(2026, 9, 27))
    assert shapes_of(planned) == {"derived", "over"}
    along = ex.spec.model_copy(
        update={
            "measures": [
                *ex.spec.measures[:2],
                Measure(label="직전", derive=Derived(op="previous", of=0)),
            ]
        }
    )
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(ex.world.snapshot, along, today_is=date(2026, 9, 27))
    assert refused.value.code == "plan.unplanned"


def test_an_outer_column_is_read_by_its_inner_position_whatever_table_is_written():
    """정의 표 over.inner: d1 with no table, or with the inner one's written beside it, is
    the inner result's d1, as phase 1 reads it (over_columns); a table written is said
    not read (over.table_ignored), the same note on both compilers. The plan refused it
    (over.column) where phase 1 answered right (csv player_total_bins, 6.2)."""
    from knoria_core.query.compiler import compile_spec

    expected = [("aos", 1), ("ios", 2)]
    for written in (None, "dw.pay"):
        spec = QuerySpec(
            answerable=True,
            over=PER_PAYER,
            measures=[Measure(table=written, aggregation="count", label="행")],
            dimensions=[Dimension(table=written or "over", column="d1", label="플랫폼")],
        )
        rows, c = answer(spec)
        assert sorted(rows) == expected
        phase1 = compile_spec(PAYING, spec)
        assert (
            sorted(tuple(_plain(v) for v in r) for r in _ran(loaded(PAYING, PAY_ROWS), phase1.sql))
            == expected
        )
        ignored = "over.table_ignored" in [n.code for n in c.notes]
        assert (
            ignored
            == (written is not None)
            == ("over.table_ignored" in [n.code for n in phase1.notes])
        )


def test_new_subjects_by_their_first_day_are_added_up_along_the_days_their_rows_bound():
    """2026-10-07 (golden, phase 1 answered and the plan refused): new payers by the day of
    their first payment, an inner query's, and their running total. A figure read along
    the bucket walks the calendar the inner rows bound (D20): a day no one first paid on
    is a row of 0, its running total carried. No note says the inner result's first day
    was not measured: its rows bound the calendar by definition."""
    first = InnerQuery(
        measures=[Measure(table="dw.pay", column="paid_on", aggregation="min", label="첫 결제일")],
        dimensions=[Dimension(table="dw.pay", column="guid", label="결제자")],
        period=PAY_DAYS,
    )
    spec = QuerySpec(
        answerable=True,
        over=first,
        measures=[
            Measure(table="over", aggregation="count", label="새 결제자"),
            Measure(label="누적", derive=Derived(op="running_total", of=0)),
        ],
        dimensions=[Dimension(table="over", column="m0", label="첫 결제일", time_grain="day")],
    )
    rows = {"dw.pay": [*PAY_ROWS["dw.pay"], (date(2026, 7, 3), "u3", "aos", 5.0)]}
    c = compile_plan(PAYING, spec, today_is=date(2026, 9, 27))
    got = [tuple(_plain(v) for v in r) for r in _ran(loaded(PAYING, rows), c.sql)]
    assert sorted(got) == [
        (date(2026, 7, 1), 2, 2),
        (date(2026, 7, 2), 0, 2),
        (date(2026, 7, 3), 1, 3),
    ]
    assert not any("재지 않아" in n.text for n in c.notes), [n.text for n in c.notes]


def test_a_share_of_an_inner_column_s_distinct_subjects_reads_them_one_row_each():
    """2026-10-07 (golden, phase 1 answered and the plan refused): payers by platform,
    each of them once a platform (the inner rows are one per payer and platform), as a
    share of all. Their distinct count adds up across the platforms the outer breakdown
    keeps (D20, phase 1's _one_row_each); one it does not keep would not, and is refused."""
    inner = InnerQuery(
        measures=[Measure(table="dw.pay", aggregation="count", label="건수")],
        dimensions=[
            Dimension(table="dw.pay", column="guid", label="결제자"),
            Dimension(table="dw.pay", column="platform", label="플랫폼"),
        ],
        period=PAY_DAYS,
    )
    spec = QuerySpec(
        answerable=True,
        over=inner,
        measures=[
            Measure(table="over", aggregation="count_distinct", column="d0", label="결제자 수"),
            Measure(label="비중", derive=Derived(op="share", of=0)),
        ],
        dimensions=[Dimension(table="over", column="d1", label="플랫폼")],
    )
    rows, _ = answer(spec)
    got = sorted((p, n, round(s, 4)) for p, n, s in rows)
    assert got == [("aos", 1, 0.3333), ("ios", 2, 0.6667)]
    # Not one row each by what is kept (the distinct payers of all platforms): refused.
    alone = spec.model_copy(update={"dimensions": []})
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(PAYING, alone, today_is=date(2026, 9, 27))
    assert refused.value.code == "derive.not_additive"
