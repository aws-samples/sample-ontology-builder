"""I5 (query/readding.py): a snapshot's count is a state of its day, so a running total,
share or sum that adds over its day is not computed, and its distinct subjects add only
where each group is of one of its days (H4, the definition's D9). One rule for the plan's
refusal, its check pass and phase 1. Found by the oracle's base world (2026-10-03):
phase 1 ran a running total of a snapshot's count along a drill-across's shared week,
and the definition called a day-by-day sum of distinct subjects undefined."""

import sys
from datetime import date
from pathlib import Path

from knoria_core.query.spec import Derived, Dimension, Measure, Period, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from oracle.generator import RandomChooser, world

W = world(RandomChooser(0))
JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))


def _both(spec: QuerySpec) -> list[str]:
    return [differ(W.snapshot, spec, W.rows, c).kind for c in ("phase1", "plan")]


def test_a_running_total_of_a_snapshot_s_count_along_a_shared_week_is_refused_by_both():
    """Phase 1 read the week as the payments' date and ran it; the snapshot's part reads
    the same week along its own day, so the total adds its days' states."""
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="o.pay", aggregation="count", label="결제"),
            Measure(table="o.daily", aggregation="count", label="인원"),
            Measure(label="누적", derive=Derived(op="running_total", of=1)),
        ],
        dimensions=[Dimension(table="o.pay", column="paid_on", label="주", time_grain="week")],
        period=JULY,
    )
    assert _both(spec) == ["refused_both", "refused_both"]


def _summed(grain: str) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[
            Measure(table="o.daily", aggregation="count_distinct", column="player_id", label="a"),
            Measure(table="o.daily", aggregation="count", label="b"),
            Measure(label="a+b", derive=Derived(op="sum", of=1, other=0)),
        ],
        dimensions=[Dimension(table="o.daily", column="base_dt", label="t", time_grain=grain)],
        period=JULY,
    )


def test_a_day_by_day_sum_of_a_snapshot_s_distinct_subjects_is_a_day_s_and_answered():
    """Each group is one of its days (H4): a subject is in one group, the sum is defined."""
    assert _both(_summed("day")) == ["match", "match"]


def test_a_group_of_several_of_a_snapshot_s_days_still_does_not_add_its_subjects():
    """The definition tightened toward H4, not toward the compilers: a week holds a subject
    of each of its days, and neither compiler nor the interpreter adds it."""
    assert _both(_summed("week")) == ["refused_both", "refused_both"]


def test_a_day_by_day_sum_across_tables_reads_each_figure_on_its_own_part():
    """The check pass read every figure on the drill-across's first part (the payments'),
    found no day of the snapshot there and called the plan a bug while the refusal, on the
    snapshot's own part, planned it (oracle seed 8065, 2026-10-04): one reading, per part."""
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="o.pay", aggregation="count", label="결제"),
            Measure(table="o.daily", aggregation="count_distinct", column="player_id", label="a"),
            Measure(label="합", derive=Derived(op="sum", of=1, other=0)),
        ],
        dimensions=[Dimension(table="o.daily", column="base_dt", label="t", time_grain="day")],
        period=JULY,
    )
    assert _both(spec) == ["match", "match"]
    weekly = spec.model_copy(
        update={"dimensions": [spec.dimensions[0].model_copy(update={"time_grain": "week"})]}
    )
    assert _both(weekly) == ["refused_both", "refused_both"]
