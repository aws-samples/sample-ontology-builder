"""A daily snapshot's code values measured as states held on or a day's change: of those
holding a value on a day, the share that held it the day before, over the newest days."""

from datetime import date, timedelta

import sqlglot
from test_query_semantics import column, loaded, snapshot, table

from knoria_core.analysis.athena import QueryResult
from knoria_core.knowledge.dynamics import (
    dynamics_columns,
    dynamics_query,
    kind_of,
    read_dynamics,
)
from knoria_core.knowledge.semantics import PAIRS, measure_semantics
from knoria_core.stats import wilson

NEWEST = date(2026, 7, 29)
DAYS = [(NEWEST - timedelta(days=n)).isoformat() for n in range(PAIRS + 1)][::-1]


def users(days=DAYS, **extra):
    return table(
        "dw.users",
        [
            column("base_dt", "string", "time", partition_key=True),
            column("guid", "string", "identifier"),
            column("user_type", "string", "code", values=["ACTIVE", "CHURN", "RETURN"]),
            column("grade", "string", "code", values=[]),  # its values not all known
        ],
        role="snapshot",
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": days[-1]},
        key_columns=["base_dt", "guid"],
        key_verified=True,
        **extra,
    )


def _rows(days=DAYS) -> list[tuple]:
    """200 users churned long ago stay CHURN; 3 more churn each day and stay; 10 others
    return each day (RETURN that day alone, ACTIVE after); 100 are ACTIVE throughout; and
    on the newest day 5 first appear, churned."""
    rows = []
    for i, day in enumerate(days):
        rows += [(day, f"old{n}", "CHURN", "g") for n in range(200)]
        rows += [(day, f"new{n}", "CHURN" if n < 3 * i else "ACTIVE", "g") for n in range(30)]
        rows += [
            (
                day,
                f"back{n}",
                "RETURN" if n // 10 == i else "ACTIVE" if n // 10 < i else "CHURN",
                "g",
            )
            for n in range(10 * len(days))
        ]
        rows += [(day, f"act{n}", "ACTIVE", "g") for n in range(100)]
    rows += [(days[-1], f"first{n}", "CHURN", "g") for n in range(5)]
    return rows


def _measured(tbl, rows):
    found = dynamics_columns(tbl)
    sql = dynamics_query(tbl, found)
    [duck] = sqlglot.transpile(sql, read="trino", write="duckdb")
    got = loaded(snapshot([tbl]), {tbl.id: rows}).sql(duck).fetchall()
    return read_dynamics([[None if v is None else str(v) for v in r] for r in got], found)


def test_a_state_held_on_is_sticky_and_a_day_s_change_a_transition():
    measured = _measured(users(), _rows())["user_type"]
    assert measured["CHURN"].kind == "sticky"
    assert measured["RETURN"].kind == "transition" and measured["RETURN"].held_share == 0.0
    assert measured["CHURN"].pairs == PAIRS


def test_a_column_whose_values_are_not_all_known_is_not_measured():
    assert [c.name for c in dynamics_columns(users())] == ["user_type"]


def test_too_few_days_say_unknown_never_a_guess():
    two = DAYS[-2:]
    measured = _measured(users(days=two), _rows(days=two))["user_type"]
    assert {d.kind for d in measured.values()} == {"unknown"}


def test_only_a_daily_snapshot_followed_by_a_verified_key_is_measured():
    assert dynamics_columns(users().model_copy(update={"role": "event"})) == []
    unverified = users().model_copy(update={"key_verified": False})
    assert dynamics_columns(unverified) == []


def test_the_kind_is_read_from_wilson_bounds_so_a_few_holders_are_mixed():
    assert kind_of([(1000, 999), (1000, 998)]).kind == "sticky"
    assert kind_of([(1000, 0), (900, 1)]).kind == "transition"
    assert kind_of([(3, 3), (2, 2)]).kind == "mixed"  # too few to be sure either way
    assert kind_of([(5, 5)]).kind == "unknown"
    low, high = wilson(35_157_585, 35_215_193)
    assert 0.998 < low < high < 0.999


def test_the_values_are_measured_within_the_budget_behind_the_metrics_movement():
    """One budget for the semantics reads: what the dynamics read is counted from it, and
    a table past what is left is not read, its earlier measurement kept by the merge."""
    tbl = users(rows=10, partition_bytes=100)
    snap = snapshot([tbl])
    ran: list[int] = []

    def within(cap):
        def run(sql):
            ran.append(cap)
            [duck] = sqlglot.transpile(sql, read="trino", write="duckdb")
            got = loaded(snap, {tbl.id: _rows()}).sql(duck).fetchall()
            return QueryResult(
                columns=[],
                rows=[[None if v is None else str(v) for v in r] for r in got],
                scanned_bytes=400,
            )

        return run

    measured, reads = measure_semantics(snap, within, 10_000, {})
    [read] = reads
    assert read.kind == "dynamics" and read.outcome == "measured" and read.scanned_bytes == 400
    [col] = [c for c in measured.tables[0].columns if c.name == "user_type"]
    assert col.value_dynamics["CHURN"].kind == "sticky"
    # No budget left: not read, the column as it was.
    unread, reads = measure_semantics(snap, within, 0, {})
    assert reads[0].outcome == "semantics.over_budget"
    assert unread.tables[0].columns[2].value_dynamics == {}
