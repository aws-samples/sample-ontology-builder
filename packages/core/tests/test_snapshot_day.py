"""A daily snapshot's day written as a condition on its key is the figures' day (D4a, e5
2026-10-02; customer adv-008): read as the period on the key, never ANDed with the newest
partition. ANDed, a day before the newest returned 0 with no word. Both compilers read it
through query/snapshot_days.py; a key condition no period can say is refused, coded. And
no query whose select requires one column to equal two values is run (contradiction.py)."""

import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.contradiction import contradiction
from knoria_core.query.plan import Unsupported, compile_plan
from knoria_core.query.plan.check import check_i17
from knoria_core.query.plan.errors import PlanBug
from knoria_core.query.spec import Condition, Measure, Period, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from oracle.generator import RandomChooser, world
from oracle.interpreter import interpret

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
    for compiler in ("phase1", "plan"):
        out = differ(SNAPSHOT, spec, ROWS, compiler)
        assert out.kind == "match", (compiler, out.kind, out.detail)


def test_a_figure_s_own_day_before_the_newest_is_that_day_not_zero():
    # adv-008's shape: the day the model wrote as the figure's condition.
    assert day_of_rows(BEFORE_NEWEST) > 0 and DAYS[-1] != BEFORE_NEWEST
    spec = QuerySpec(answerable=True, measures=[counted(on_key("=", BEFORE_NEWEST))])
    _same_on_all(spec, day_of_rows(BEFORE_NEWEST))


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
        # A day beside the question's period.
        QuerySpec(
            answerable=True,
            measures=[counted(on_key("=", BEFORE_NEWEST))],
            period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
        ),
        # A day for one figure of two: it would be the other's too.
        QuerySpec(
            answerable=True,
            measures=[counted(on_key("=", BEFORE_NEWEST)), counted()],
        ),
    ],
)
def test_a_key_condition_no_period_can_say_is_refused_by_both_coded(spec):
    with pytest.raises(CompileError, match=r"^\[snapshot\.day_condition\]"):
        compile_spec(SNAPSHOT, spec)
    with pytest.raises(Unsupported) as refused:
        compile_plan(SNAPSHOT, spec, today_is=TODAY)
    assert refused.value.code == "snapshot.day_condition"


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
    # The question's condition and a figure's own on one column, two values: refused by
    # phase 1 and the interpreter alike, never answered 0.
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
    assert differ(SNAPSHOT, both, ROWS, "phase1").kind == "refused_both"
