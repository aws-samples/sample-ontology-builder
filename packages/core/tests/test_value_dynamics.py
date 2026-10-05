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
    assert read.estimate is not None and read.estimate.table == tbl.id
    [col] = [c for c in measured.tables[0].columns if c.name == "user_type"]
    assert col.value_dynamics["CHURN"].kind == "sticky"
    # No budget left: not read, the column as it was.
    unread, reads = measure_semantics(snap, within, 0, {})
    assert reads[0].outcome == "semantics.over_budget"
    assert unread.tables[0].columns[2].value_dynamics == {}


def test_the_values_measured_are_the_dictionary_s_so_a_rare_one_the_sample_missed_is_too():
    """A profile's sample missed RETURN (a day's change is rare): measured on the code
    dictionary's codes it is a transition, and the column a lifecycle, whatever the
    sample saw; the column's own values stay as profiled."""
    from knoria_core.knowledge.dynamics import lifecycle
    from knoria_core.knowledge.model import CodeDomain

    domain = CodeDomain(
        id="dw.codes:group=USER_TYPE", table="dw.codes", code_column="code", label_column=None,
        values={"ACTIVE": "활성", "CHURN": "이탈", "RETURN": "복귀", "NRU": "신규"},
    )  # fmt: skip
    missed = users()
    columns = [
        c.model_copy(update={"values": ["ACTIVE", "CHURN"], "code_domain": domain.id})
        if c.name == "user_type"
        else c
        for c in missed.columns
    ]
    missed = missed.model_copy(update={"columns": columns, "rows": 10, "partition_bytes": 100})
    [found] = dynamics_columns(missed, [domain])
    assert found.values == ["ACTIVE", "CHURN", "RETURN", "NRU"]
    assert dynamics_columns(missed)[0].values == ["ACTIVE", "CHURN"]  # no dictionary
    snap = snapshot([missed]).model_copy(update={"code_domains": [domain]})

    def within(cap):
        def run(sql):
            [duck] = sqlglot.transpile(sql, read="trino", write="duckdb")
            got = loaded(snap, {missed.id: _rows()}).sql(duck).fetchall()
            rows = [[None if v is None else str(v) for v in r] for r in got]
            return QueryResult(columns=[], rows=rows, scanned_bytes=400)

        return run

    measured, _ = measure_semantics(snap, within, 10_000, {})
    [col] = [c for c in measured.tables[0].columns if c.name == "user_type"]
    assert col.value_dynamics["RETURN"].kind == "transition"
    assert col.value_dynamics["NRU"].kind == "unknown"  # a code no row holds: said nothing of
    assert lifecycle(col) and col.values == ["ACTIVE", "CHURN"]


def test_a_column_not_read_this_time_keeps_its_dictionary_s_dynamics_whatever_its_sample():
    """Not read (past the budget), a column keeps what the version before measured: every
    code of the same dictionary, not only those this analysis's sample saw; of no
    dictionary, the values it still holds."""
    from knoria_core.knowledge.merge import _carried
    from knoria_core.knowledge.model import ValueDynamics

    measured = {
        "CHURN": ValueDynamics(kind="sticky", held_share=0.99, pairs=7),
        "RETURN": ValueDynamics(kind="transition", held_share=0.0, pairs=7),
    }
    [old] = [c for c in users().columns if c.name == "user_type"]
    old = old.model_copy(update={"value_dynamics": measured, "code_domain": "dw.codes:g=1"})
    fresh = old.model_copy(update={"value_dynamics": {}, "values": ["ACTIVE", "CHURN"]})
    assert set(_carried(fresh, old).value_dynamics) == {"CHURN", "RETURN"}
    plain = fresh.model_copy(update={"code_domain": None})
    assert set(_carried(plain, old.model_copy(update={"code_domain": None})).value_dynamics) == {
        "CHURN"
    }
