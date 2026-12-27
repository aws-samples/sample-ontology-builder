"""A dated partition key's day written as a condition is the figures' day (D4a): read as
the period on the key, never ANDed with the newest partition. ANDed, a day before the
newest returned 0 with no word, of a daily snapshot or of an event table alike. Both
compilers read it through query/key_days.py; a key condition no period can say is
refused, coded. A question requiring one column to equal two values is refused before
any SQL (contradiction.in_spec), and no SQL a compiler writes requires it (I17,
contradiction.contradiction)."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.query.contradiction import contradiction
from core.query.plan import Unsupported, compile_plan
from core.query.plan.check import check_i17
from core.query.plan.errors import PlanBug
from core.query.spec import (
    Condition,
    ConditionTree,
    Dimension,
    InnerQuery,
    Measure,
    Period,
    QuerySpec,
)

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from oracle.generator import RandomChooser, world
from oracle.interpreter import interpret
from test_query_semantics import compiled

from core.query.plan import PlanRefusal

WORLD = world(RandomChooser(0))
SNAPSHOT, ROWS = WORLD.snapshot, WORLD.rows
# The world's daily snapshot holds two days; its newest partition is the second.
DAYS = sorted({r[0] for r in ROWS["o.daily"]})
BEFORE_NEWEST = DAYS[0]
TODAY = date(2026, 7, 7)


def day_of_rows(day: str) -> int:
    return sum(1 for r in ROWS["o.daily"] if r[0] == day)


def on_key(op: str, value) -> Condition:
    return Condition(table="o.daily", column="base_dt", op=op, value=value)


def counted(*filters: Condition) -> Measure:
    return Measure(table="o.daily", aggregation="count", label="n", filters=list(filters))


def _same_on_all(spec: QuerySpec, want: int) -> None:
    assert [r.values for r in interpret(SNAPSHOT, spec, ROWS).rows] == [(want,)]
    out = differ(SNAPSHOT, spec, ROWS)
    assert out.kind == "match", (out.kind, out.detail)


def test_a_figure_s_own_day_before_the_newest_is_that_day_not_zero():
    # adv-008's shape: the day the model wrote as the figure's condition.
    assert day_of_rows(BEFORE_NEWEST) > 0 and DAYS[-1] != BEFORE_NEWEST
    spec = QuerySpec(answerable=True, measures=[counted(on_key("=", BEFORE_NEWEST))])
    _same_on_all(spec, day_of_rows(BEFORE_NEWEST))


def test_a_median_s_own_day_before_the_newest_is_that_day_alone_or_beside_a_count():
    """A median whose own condition is the day (read through the snapshot's day joined
    beside the rows, as a count's): that day's median, alone and beside a count of the
    same day, as the interpreter answers (a median's rows are read once its value is
    lowered, its day's join among them: plan/median.median_query)."""
    of_day = [on_key("=", BEFORE_NEWEST)]
    median = Measure(
        table="o.daily", aggregation="median", column="level", label="m", filters=of_day
    )
    for measures in ([median], [median, counted(*of_day)]):
        spec = QuerySpec(answerable=True, measures=measures)
        out = differ(SNAPSHOT, spec, ROWS)
        assert out.kind == "match", (out.kind, out.detail)


def test_a_question_s_day_or_range_on_the_key_is_its_period():
    asked = QuerySpec(answerable=True, measures=[counted()], filters=[on_key("=", BEFORE_NEWEST)])
    _same_on_all(asked, day_of_rows(BEFORE_NEWEST))
    # A count over a range of a snapshot's days reads one day (D5): the newest of them.
    ranged = asked.model_copy(update={"filters": [on_key("between", [DAYS[0], DAYS[-1]])]})
    _same_on_all(ranged, day_of_rows(DAYS[-1]))


@pytest.mark.parametrize(
    "spec",
    [
        # A list of days: no period says it.
        QuerySpec(answerable=True, measures=[counted(on_key("in", [DAYS[0], "2026-06-30"]))]),
        # A day for one figure of two: it would be the other's too.
        QuerySpec(
            answerable=True,
            measures=[counted(on_key("=", BEFORE_NEWEST)), counted()],
        ),
    ],
)
def test_a_key_condition_no_period_can_say_is_refused_by_both_coded(spec):
    with pytest.raises(PlanRefusal) as refused:
        compiled(SNAPSHOT, spec)
    assert refused.value.code == "period.key_condition"
    with pytest.raises(Unsupported) as refused:
        compile_plan(SNAPSHOT, spec, today_is=TODAY)
    assert refused.value.code == "period.key_condition"


def test_a_snapshot_s_day_beside_a_period_is_refused_by_both():
    # D5 reads one day of the period; a day condition beside it would meet that day.
    spec = QuerySpec(
        answerable=True,
        measures=[counted(on_key("=", BEFORE_NEWEST))],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    assert differ(SNAPSHOT, spec, ROWS).kind == "refused_both"


def test_an_event_table_s_partition_key_day_is_its_period_too():
    # The oracle's draw 7183: payments of a day not the newest, the key partitioning them.
    w = world(RandomChooser(0))
    pay = next(t for t in w.snapshot.tables if t.id == "o.pay")
    keyed = pay.model_copy(
        update={
            "temporal_partition_keys": ["paid_on"],
            "latest_partition": {"paid_on": "2026-08-03"},
            "columns": [
                c.model_copy(update={"partition_key": True}) if c.name == "paid_on" else c
                for c in pay.columns
            ],
        }
    )
    snapshot = w.snapshot.model_copy(
        update={"tables": [keyed if t.id == "o.pay" else t for t in w.snapshot.tables]}
    )
    days = sorted({r[0] for r in w.rows["o.pay"]})
    day = next(d for d in days if str(d) != "2026-08-03")
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="o.pay", aggregation="count", label="n")],
        filters=[Condition(table="o.pay", column="paid_on", op="=", value=str(day))],
    )
    want = sum(1 for r in w.rows["o.pay"] if str(r[0]) == str(day))
    assert want > 0
    assert [r.values for r in interpret(snapshot, spec, w.rows).rows] == [(want,)]
    out = differ(snapshot, spec, w.rows)
    assert out.kind == "match", (out.kind, out.detail)


def test_a_select_requiring_one_column_to_be_two_values_is_never_run():
    pinned = (
        "SELECT COUNT(CASE WHEN t.base_dt = '2026-07-28' THEN 1 END) FROM d AS t"
        " WHERE t.base_dt = '2026-07-29'"
    )
    assert contradiction(pinned) == "t.base_dt"
    # One day written two ways is one value; an OR's branches are alternatives.
    assert (
        contradiction("SELECT 1 FROM d AS t WHERE t.k = '2026-07-29' AND t.k = '20260729'") is None
    )
    assert contradiction("SELECT 1 FROM d AS t WHERE (t.p = 'a' OR t.p = 'b')") is None
    with pytest.raises(PlanBug) as bug:
        check_i17(pinned)
    assert bug.value.code == "bug.contradiction"
    # The question's condition and a figure's own on one column, two values; or `in` one
    # value beside `=` another: refused by the compiler and the interpreter alike.
    both = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="o.pay",
                aggregation="count",
                label="n",
                filters=[Condition(table="o.pay", column="platform", op="=", value="aos")],
            )
        ],
        filters=[Condition(table="o.pay", column="platform", op="=", value="ios")],
    )
    assert differ(SNAPSHOT, both, ROWS).kind == "refused_both"
    listed = both.model_copy(
        update={
            "measures": [Measure(table="o.pay", aggregation="count", label="n")],
            "filters": [
                Condition(table="o.pay", column="platform", op="in", value=["ios"]),
                Condition(table="o.pay", column="platform", op="=", value="aos"),
            ],
        }
    )
    assert differ(SNAPSHOT, listed, ROWS).kind == "refused_both"


def test_a_question_s_condition_against_its_metric_s_own_is_refused_by_both():
    # The oracle's draws 4282/4819/8228: a metric of aos payments, asked of ios ones.
    metric = next(m for m in SNAPSHOT.metrics if m.filters)
    f = metric.filters[0]
    other = Condition(table=metric.table, column=f.column, op="=", value=f"{f.value}_other")
    spec = QuerySpec(
        answerable=True, measures=[Measure(metric=metric.id, label="m")], filters=[other]
    )
    assert differ(SNAPSHOT, spec, ROWS).kind == "refused_both"


def test_one_figure_s_own_conditions_asking_one_column_two_values_are_refused_by_both():
    """Two conditions of one measure on one column (= one value and = another) meet no
    row; unrefused, the figure would be 0, or a PlanBug (I17) in the plan. Refused
    before SQL like any other contradiction, beside a figure that has none; and a
    figure's CASE asking it is never run."""
    pay = "o.pay"
    two = [
        Condition(table=pay, column="platform", op="=", value="aos"),
        Condition(table=pay, column="platform", op="in", value=["ios"]),
    ]
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table=pay, aggregation="count", label="n", filters=two),
            Measure(table=pay, aggregation="count", label="all"),
        ],
    )
    assert differ(SNAPSHOT, spec, ROWS).kind == "refused_both"
    with pytest.raises(Unsupported) as refused:
        compile_plan(SNAPSHOT, spec, today_is=TODAY)
    assert refused.value.code == "spec.contradiction"
    cased = "SELECT COUNT(CASE WHEN t.p = 'a' AND t.p = 'b' THEN 1 END), COUNT(*) FROM d AS t"
    assert contradiction(cased) == "t.p"


def test_an_inner_query_s_key_day_is_its_own_period():
    # The oracle's draw 8513: the inner query fixes the partition key to a day, no period.
    from core.query.key_days import as_period

    inner = InnerQuery(
        measures=[Measure(table="o.daily", aggregation="count", label="n")],
        dimensions=[Dimension(table="o.daily", column="player_id", label="대상")],
        filters=[on_key("=", BEFORE_NEWEST)],
    )
    spec = QuerySpec(
        answerable=True,
        over=inner,
        measures=[Measure(table="over", aggregation="count", label="대상 수")],
    )
    lifted = as_period(SNAPSHOT, spec)
    assert lifted.over is not None and lifted.over.filters == []
    assert lifted.over.period is not None and str(lifted.over.period.start) == BEFORE_NEWEST


@pytest.mark.parametrize("own", [False, True])
@pytest.mark.parametrize("nested", [False, True])
def test_a_key_day_all_the_rows_of_an_inner_query_hold_is_its_period_inside_a_tree(own, nested):
    # As of a question not asked over: the newest day is not read and then held to another.
    named = Condition(table="o.daily", column="player_id", op="is not null")
    day: Condition | ConditionTree = on_key("=", BEFORE_NEWEST)
    held = [ConditionTree(all_of=[ConditionTree(all_of=[day]) if nested else day, named])]
    spec = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=[
                Measure(
                    table="o.daily", aggregation="count", label="n", filters=held if own else []
                )
            ],
            dimensions=[Dimension(table="o.daily", column="player_id", label="대상")],
            filters=[] if own else held,
        ),
        measures=[Measure(table="over", column="m0", aggregation="sum", label="행 수")],
    )
    _same_on_all(spec, day_of_rows(BEFORE_NEWEST))
