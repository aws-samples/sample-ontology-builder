"""A question over an inner one through the plan compiler (compiler_semantics.ko.txt,
`over.inner`): the inner query's rows, counted again."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.nodes import InnerRows, walk
from core.query.spec import (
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


def test_a_condition_on_the_inner_rows_is_said_by_the_inner_names():
    """What the note calls the column is what the question called it, not its place (d1)."""
    payer, platform = PER_PAYER.dimensions
    month = Dimension(table="dw.pay", column="paid_on", label="달", time_grain="month")
    for by, column_, value, named in (
        (platform, "d1", "aos", "플랫폼"),
        (month, "d1", "2026-06-01", "달"),
        (platform, "m0", "100", "결제액"),
    ):
        _, c = answer(
            QuerySpec(
                answerable=True,
                over=PER_PAYER.model_copy(update={"dimensions": [payer, by]}),
                measures=[Measure(table="over", aggregation="count", label="행")],
                filters=[Condition(table="over", column=column_, op="!=", value=value)],
            )
        )
        [said] = [n for n in c.notes if n.code == "filter.null_kept"]
        assert said.params["column"].split(".")[-1] == named


def test_steps_beside_a_tree_over_inner_rows_are_left_to_another_path_not_crashed():
    from core.query.spec import ConditionTree, Funnel

    steps = Funnel.model_validate(
        {
            "table": "dw.pay",
            "subject": "guid",
            "time": "paid_on",
            "steps": [{"label": "first"}, {"label": "second"}],
        }
    )
    either = ConditionTree(
        any_of=[
            Condition(table="over", column="m0", op=">", value="100"),
            Condition(table="over", column="d1", op="=", value="aos"),
        ]
    )
    with pytest.raises(PlanRefusal) as refused:
        answer(QuerySpec(answerable=True, over=PER_PAYER, funnel=steps, filters=[either]))
    assert refused.value.code == "plan.unplanned"
    assert refused.value.params == {"field": "filters[0]"}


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
    notes read it there (it was read in the outer breakdowns, of none: a crash). Its rows
    are the days each payer paid on (empty.zero, 2026-12-08 ruling): a day a payer paid
    nothing is no row of the inner query (it was, its sum 0)."""
    per_day = PER_PAYER.model_copy(
        update={
            "dimensions": [
                Dimension(table="dw.pay", column="guid", label="결제자"),
                Dimension(table="dw.pay", column="paid_on", label="일", time_grain="day"),
            ]
        }
    )
    # The days each of the two payers paid on (u1 on two, u2 on one): three rows; their
    # sum of amounts is 300.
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


def test_an_inner_figure_of_gaps_is_said_by_its_label():
    from core.query.spec import Gap

    gaps = InnerQuery(
        measures=[
            Measure(
                table="dw.pay",
                aggregation="avg",
                label="결제 간격",
                gap=Gap(by="paid_on", per="guid", unit="day"),
            )
        ],
        dimensions=[Dimension(table="dw.pay", column="guid", label="결제자")],
        period=PAY_DAYS,
    )
    spec = QuerySpec(
        answerable=True,
        over=gaps,
        measures=[Measure(table="over", aggregation="avg", column="m0", label="평균 간격")],
    )
    c = compile_plan(PAYING, spec, today_is=date(2026, 9, 27))
    [said] = [n for n in c.notes if n.code == "measure.gap"]
    assert said.params["measure"] == "결제 간격"


def test_an_outer_time_bucket_of_an_inner_value_is_a_breakdown_with_no_calendar():
    """(D9's own-time rule) Payers by the day of their last payment: the
    bucket is of a value of the inner rows, not any figure's own time, so it groups those
    rows like bins and walks no calendar: no day of 0 between or around them. Phase 1
    reads it the same way."""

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


def test_a_figure_of_two_outer_ones_by_a_bucket_of_an_inner_value_walks_no_calendar_either():
    """Oracle seed 7994: with a figure of two outer ones beside them, the outer counts by
    the month of an inner date walk no calendar on either compiler, no row of 0 for a day
    no inner row is of. An inner query's result has no dated columns (D9): the bucket
    groups its rows, as without the figure."""
    from core.query.spec import Derived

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


def test_a_ratio_of_two_outer_counts_over_an_inner_query_answers_as_the_definition():
    """The repeat buyers' shape: the share of the inner rows whose figure is at least k is
    planned, as phase 1 answers it. A figure of two outer ones in a group is planned as a
    table's (D20), with the interpreter's own definition beside it; one read along time
    stays unplanned."""
    from oracle.engine import differ
    from oracle.generator import RandomChooser, over_example
    from oracle.shapes import shapes_of

    from core.query.plan import PlanRefusal
    from core.query.spec import Derived

    # The first draw of the shape: a figure of two outer ones, by a group (the draws move
    # as the generator grows, so the seed is searched, not fixed).
    ex = next(
        e
        for e in (over_example(RandomChooser(seed)) for seed in range(500))
        if any(m.derive for m in e.spec.measures) and e.spec.dimensions
    )
    assert differ(ex.world.snapshot, ex.spec, ex.world.rows).kind == "match"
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
    """Definition table over.inner: d1 with no table, or with the inner one's written
    beside it, is the inner result's d1, as phase 1 read it (over_columns); a table written
    is said not read (over.table_ignored), never refused (over.column)."""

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
        ignored = "over.table_ignored" in [n.code for n in c.notes]
        assert ignored == (written is not None)


def test_new_subjects_by_their_first_day_are_added_up_along_the_days_their_rows_bound():
    """A golden case phase 1 answers, which the plan must not refuse: new payers by the day of
    their first payment, an inner query's, and their running total. A figure read along
    the bucket walks the calendar the inner rows bound (D20), its running total carried
    over a day no one first paid on; that day is a row, of 0, only where the question
    asks for every day (empty.zero, 2026-12-08 ruling). No note says the inner result's
    first day was not measured: its rows bound the calendar by definition."""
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

    def ran(asked):
        c = compile_plan(PAYING, asked, today_is=date(2026, 9, 27))
        assert not any("재지 않아" in n.text for n in c.notes), [n.text for n in c.notes]
        return sorted(tuple(_plain(v) for v in r) for r in _ran(loaded(PAYING, rows), c.sql))

    assert ran(spec) == [(date(2026, 7, 1), 2, 2), (date(2026, 7, 3), 1, 3)]
    every = spec.model_copy(
        update={"dimensions": [spec.dimensions[0].model_copy(update={"fill": True})]}
    )
    assert ran(every) == [
        (date(2026, 7, 1), 2, 2),
        (date(2026, 7, 2), 0, 2),
        (date(2026, 7, 3), 1, 3),
    ]


def test_a_share_of_an_inner_column_s_distinct_subjects_reads_them_one_row_each():
    """A golden case phase 1 answers, which the plan must not refuse: payers by platform,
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


def test_the_inner_rows_are_the_subjects_its_figures_count_of_their_own_conditions():
    """Definition table over.inner (over.population): u1 paid on aos and ios, u2 on ios. An
    inner figure of aos alone has u1 alone as its rows; two figures, of aos and of a
    platform no one paid on, have the rows either counts (u1), each its own among them; of
    aos and of ios, both payers (planned as the rows any figure counts, was
    plan.unplanned)."""
    aos, ios, web = (
        Condition(table="dw.pay", column="platform", op="=", value=v) for v in ("aos", "ios", "web")
    )

    def per_payer(*conditions):
        return InnerQuery(
            measures=[
                Measure(table="dw.pay", column="amt", aggregation="sum", label=f"f{i}", filters=[c])
                for i, c in enumerate(conditions)
            ],
            dimensions=[Dimension(table="dw.pay", column="guid", label="결제자")],
            period=PAY_DAYS,
        )

    def counted(inner, *more):
        return QuerySpec(
            answerable=True,
            over=inner,
            measures=[Measure(table="over", aggregation="count", label="행"), *more],
        )

    rows, _ = answer(counted(per_payer(aos)))
    assert rows == [(1,)]
    second = Measure(table="over", column="m1", aggregation="sum", label="둘째")
    rows, c = answer(counted(per_payer(aos, web), second))
    assert rows == [(1, 0.0)]
    assert "over.population_any" in [n.code for n in c.notes]
    rows, _ = answer(counted(per_payer(aos, ios), second))
    assert rows == [(2, 200.0)]


def test_a_sense_of_time_asked_over_an_inner_query_is_read_on_its_figures():
    """The figures a question over an inner one counts are the inner query's: a sense
    stated (over the period) is read on them, as of a question of its own, and consumed
    there; the outer figures have no time (was refused as sense.no_time). A day's state
    asked of payments is refused as of the inner question alone."""
    from core.query.settle import by_sense

    def asked(sense):
        return QuerySpec(
            answerable=True,
            over=PER_PAYER,
            time_sense=sense,
            measures=[Measure(table="over", column="m0", aggregation="avg", label="1인당")],
        )

    reading = by_sense(PAYING, asked("period"))
    assert not reading.refused and reading.read == (0,)
    c = compile_plan(PAYING, reading.spec, today_is=date(2026, 9, 27), sense_read=reading.read)
    rows = [tuple(_plain(v) for v in r) for r in _ran(loaded(PAYING, PAY_ROWS), c.sql)]
    assert rows == [(100.0,)]  # u1 aos 100 and ios 100, u2 ios 100: three payer-platforms
    assert by_sense(PAYING, asked("day_state")).code == "sense.event_period"
