"""With no period, a question read as a series of an event table reads its every
partition (D4), and so do its rows elsewhere: "whose players have no payment" asked by the
week of the shipping date reads the payments of every partition, as the figure does, not
the newest partition alone. Phase 1 read the newest one wherever no bucket was on the
partition key itself: a player who paid before it counted as having no payment (the
oracle's base world, seed 4702: counts of 1 where the interpreter has 0)."""

import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.query.spec import Dimension, Measure, QuerySpec, RowsIn

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from oracle.generator import RandomChooser, _col, _join, _table, world
from oracle.interpreter import interpret

PLAYERS = _table(
    "o.players",
    [_col("player_id", "string", "identifier")],
    role="dimension",
    key_columns=["player_id"],
    key_verified=True,
)
PAY = _table(
    "o.pay",
    [
        _col("paid_on", "string", "time", partition_key=True),
        _col("player_id", "string", "identifier"),
        _col("amt", "double", "measure"),
        _col("shipped_on", "date", "time"),
    ],
    temporal_partition_keys=["paid_on"],
    latest_partition={"paid_on": "2026-07-08"},
)
LOGINS = _table(
    "o.logins",
    [_col("login_on", "date", "time"), _col("player_id", "string", "identifier")],
)
SNAPSHOT = world(RandomChooser(0)).snapshot.model_copy(
    update={
        "tables": [PLAYERS, PAY, LOGINS],
        "joins": [
            _join("o.pay", "o.players", [("player_id", "player_id")], False),
            _join("o.logins", "o.players", [("player_id", "player_id")], False),
        ],
        "metrics": [],
    }
)
ROWS = {
    "o.players": [("p1",), ("p2",), ("p3",)],
    # p1 paid in a partition before the newest; p2 in the newest.
    "o.pay": [
        ("2026-07-01", "p1", 2.0, date(2026, 7, 1)),
        ("2026-07-08", "p2", 3.0, date(2026, 7, 9)),
    ],
    # p3 never paid.
    "o.logins": [(date(2026, 7, 2), "p1"), (date(2026, 7, 3), "p3")],
}
NO_PAYMENT = RowsIn(table="o.pay", present=False)
SHIPPED = Dimension(table="o.pay", column="shipped_on", label="주", time_grain="week")
LOGGED = Dimension(table="o.logins", column="login_on", label="주", time_grain="week")
PAYMENTS = Measure(table="o.pay", aggregation="count", label="결제")


def _answered(spec: QuerySpec) -> set:
    for compiler in ("phase1", "plan"):
        out = differ(SNAPSHOT, spec, ROWS, compiler)
        assert out.kind == "match", (compiler, out.kind, out.detail)
    return {r.values for r in interpret(SNAPSHOT, spec, ROWS).rows}


@pytest.mark.parametrize(
    "spec",
    [
        # The figure's own rows_in, the question's, and a breakdown by it.
        QuerySpec(
            answerable=True,
            measures=[PAYMENTS.model_copy(update={"rows_in": [NO_PAYMENT]})],
            dimensions=[SHIPPED],
        ),
        QuerySpec(answerable=True, measures=[PAYMENTS], dimensions=[SHIPPED], rows_in=[NO_PAYMENT]),
    ],
)
def test_the_payments_of_a_series_by_another_date_are_read_in_every_partition(spec):
    # Every payment is of a player who paid: none counted, whatever partition it is in.
    assert _answered(spec) <= {(date(2026, 6, 29), 0), (date(2026, 7, 6), 0)}


def test_a_breakdown_by_having_paid_counts_a_payment_before_the_newest_partition_as_paid():
    by_paid = Dimension(table="o.pay", label="결제", rows_in=RowsIn(table="o.pay"))
    spec = QuerySpec(answerable=True, measures=[PAYMENTS], dimensions=[SHIPPED, by_paid])
    assert {r[1:] for r in _answered(spec)} == {("있음", 1)}


def test_beside_the_payments_figure_the_logins_of_players_who_never_paid_read_every_partition():
    """Logins by their week, the payments a figure beside them: p1 paid before the newest
    partition and is not among those who never paid; p3 is."""
    never_paid = Measure(table="o.logins", aggregation="count", label="접속", rows_in=[NO_PAYMENT])
    paid = Measure(table="o.pay", aggregation="sum", column="amt", label="결제액")
    spec = QuerySpec(answerable=True, measures=[never_paid, paid], dimensions=[LOGGED])
    assert {r[:2] for r in _answered(spec)} == {(date(2026, 6, 29), 1), (date(2026, 7, 6), 0)}
