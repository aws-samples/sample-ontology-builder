"""A bucket before a figure's own table's first known partition is not covered, a period
asked or not (D6, decided 2026-10-02): a count or sum there is empty, not 0, and the answer
says from when the table holds data. The exception D6 once made for a question of no period
was for a first day the knowledge did not know; it knows it now (earliest_partition)."""

import sys
from pathlib import Path

from knoria_core.query.compiler import compile_spec
from knoria_core.query.plan import compile_plan
from knoria_core.query.spec import Dimension, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from datetime import date

from oracle.engine import differ
from oracle.generator import RandomChooser, _col, _table, world
from oracle.interpreter import interpret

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
    spec = QuerySpec(answerable=True, measures=[LOGINS_COUNTED, PAID], dimensions=[BY_DAY])
    want = {
        (date(2026, 6, 30), 1, None),
        (date(2026, 7, 1), 0, 0),
        (date(2026, 7, 2), 1, 1),
    }
    assert {r.values for r in interpret(SNAPSHOT, spec, ROWS).rows} == want
    for compiler in ("phase1", "plan"):
        out = differ(SNAPSHOT, spec, ROWS, compiler)
        assert out.kind == "match", (compiler, out.kind, out.detail)
    # Said, by both: from when the table holds data.
    phase1 = compile_spec(SNAPSHOT, spec)
    plan = compile_plan(SNAPSHOT, spec, today_is=TODAY)
    assert "empty.before_earliest" in {n.code for n in phase1.notes}
    assert "empty.before_earliest" in {n.code for n in [*plan.head, *plan.notes]}


def test_a_trend_of_one_table_starts_at_its_own_data_and_is_unchanged():
    spec = QuerySpec(
        answerable=True,
        measures=[PAID],
        dimensions=[Dimension(table="o.pay", column="paid_on", label="일", time_grain="day")],
    )
    assert {r.values for r in interpret(SNAPSHOT, spec, ROWS).rows} == {
        (date(2026, 7, 1), 0),
        (date(2026, 7, 2), 1),
    }
    for compiler in ("phase1", "plan"):
        out = differ(SNAPSHOT, spec, ROWS, compiler)
        assert out.kind == "match", (compiler, out.kind, out.detail)
