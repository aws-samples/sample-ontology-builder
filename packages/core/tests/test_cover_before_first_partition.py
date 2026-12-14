"""A bucket before a figure's own table's first known partition is not covered, a period
asked or not (D6): a count or sum there is empty, not 0, and the answer says from when the
table holds data. A question of no period has no exception: the knowledge knows the first
day (earliest_partition)."""

import sys
from pathlib import Path

from core.query.plan import compile_plan
from core.query.spec import Dimension, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from datetime import date

from oracle.engine import differ
from oracle.generator import RandomChooser, _col, _table, world
from oracle.interpreter import interpret


def every_bucket(d: Dimension) -> Dimension:
    """A time dimension asked to fill: every bucket of the calendar a row, one of no rows
    too. The tests of the calendar's own rules ask it; unasked, a bucket is a row only
    where its group has rows (empty.zero, 2026-12-08 user ruling)."""
    return d.model_copy(update={"fill": True})


LOGINS = _table(
    "o.logins",
    [_col("login_on", "date", "time"), _col("player_id", "string", "identifier")],
)
PAY = _table(
    "o.pay",
    [
        _col("paid_on", "string", "time", partition_key=True),
        _col("player_id", "string", "identifier"),
    ],
    temporal_partition_keys=["paid_on"],
    earliest_partition={"paid_on": "2026-07-01"},
    latest_partition={"paid_on": "2026-07-02"},
)
SNAPSHOT = world(RandomChooser(0)).snapshot.model_copy(
    update={"tables": [LOGINS, PAY], "joins": [], "metrics": []}
)
ROWS = {
    "o.logins": [(date(2026, 6, 30), "p1"), (date(2026, 7, 2), "p1")],
    "o.pay": [("2026-07-02", "p1")],
}
BY_DAY = Dimension(table="o.logins", column="login_on", label="일", time_grain="day")
LOGINS_COUNTED = Measure(table="o.logins", aggregation="count", label="접속")
PAID = Measure(table="o.pay", aggregation="count", label="결제")
TODAY = date(2026, 7, 3)


def test_a_bucket_before_a_figure_tables_first_partition_is_empty_with_no_period():
    spec = QuerySpec(
        answerable=True, measures=[LOGINS_COUNTED, PAID], dimensions=[every_bucket(BY_DAY)]
    )
    want = {
        (date(2026, 6, 30), 1, None),
        (date(2026, 7, 1), 0, 0),
        (date(2026, 7, 2), 1, 1),
    }
    assert {r.values for r in interpret(SNAPSHOT, spec, ROWS).rows} == want
    out = differ(SNAPSHOT, spec, ROWS)
    assert out.kind == "match", (out.kind, out.detail)
    # Said: from when the table holds data.
    plan = compile_plan(SNAPSHOT, spec, today_is=TODAY)
    assert "empty.before_earliest" in {n.code for n in [*plan.head, *plan.notes]}


def test_a_trend_of_one_table_starts_at_its_own_data_and_is_unchanged():
    spec = QuerySpec(
        answerable=True,
        measures=[PAID],
        dimensions=[
            Dimension(table="o.pay", column="paid_on", label="일", time_grain="day", fill=True)
        ],
    )
    assert {r.values for r in interpret(SNAPSHOT, spec, ROWS).rows} == {
        (date(2026, 7, 1), 0),
        (date(2026, 7, 2), 1),
    }
    out = differ(SNAPSHOT, spec, ROWS)
    assert out.kind == "match", (out.kind, out.detail)
