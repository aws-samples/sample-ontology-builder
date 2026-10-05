"""What a metric's number is in time, measured from how its column moves per entity
across consecutive days: never down and growing for some, a total to date; down as well,
a day's state; too still, or too few days, unknown."""

from datetime import date, timedelta

import pytest
import sqlglot
from test_query_semantics import column, loaded, snapshot, table

from knoria_core.analysis.athena import QueryResult
from knoria_core.analysis.interpret import Filter
from knoria_core.analysis.profile import ColumnProfile, TableProfile, ValueCount
from knoria_core.knowledge.model import MetricKnowledge
from knoria_core.knowledge.semantics import (
    PairCount,
    classify,
    measure_semantics,
    movement_query,
    probe_query,
    upper_bound,
)


def p(compared, down, up):
    return PairCount(compared, down, up)


@pytest.mark.parametrize(
    ("pairs", "word"),
    [
        ([p(100, 0, 3), p(100, 0, 5)], "cumulative"),  # never down, growing
        ([p(100, 0, 0), p(100, 4, 6)], "state"),  # a quiet day, then a reset
        ([p(100, 0, 0), p(100, 0, 0)], "unknown"),  # too still to tell
        ([p(100, 0, 9)], "unknown"),  # one pair is not enough
        ([p(100, 1, 40), p(100, 0, 30)], "state"),  # one entity down: not a total
        ([p(100_000, 0, 150), p(100_000, 0, 0)], "cumulative"),  # 0.15% grew on one day
        ([p(100_000, 0, 5), p(100_000, 0, 0)], "unknown"),  # under the growing share
    ],
)
def test_the_movement_across_days_says_what_a_column_is(pairs, word):
    assert classify(pairs) == word


NEWEST = date(2026, 7, 29)
BUDGET = 100 * 1024**3


def daily(columns):
    return table(
        "dw.users",
        [
            column("base_dt", "string", "time", partition_key=True),
            column("uid", "string", "identifier"),
            *columns,
        ],
        role="snapshot",
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": NEWEST.isoformat()},
        key_columns=["base_dt", "uid"],
        key_verified=True,
    )


USERS = daily(
    [column("paid_total", "bigint", "measure"), column("paid_today", "bigint", "measure")]
)


def metric(name, target=None, filters=(), aggregation="count_distinct", table_id="dw.users"):
    return MetricKnowledge(
        id=f"{table_id}.{name}",
        name=name,
        label="활성 유저 수",
        table=table_id,
        aggregation=aggregation,
        target_column=target,
        time_column="base_dt",
        filters=list(filters),
    )


def rows_over(days: int):
    """Eight days of three users: a running total that grows, a day's count that resets."""
    rows = []
    for back in range(days):
        day = (NEWEST - timedelta(days=back)).isoformat()
        for u in range(3):
            total = 10 * (days - back) + u  # grows every day
            today = (days - back + u) % 3  # 0, 1, 2 and back to 0
            rows.append((day, f"u{u}", total, today))
    return rows


def query_on(known, rows):
    db = loaded(known, rows)

    def run(sql):
        [duck] = sqlglot.transpile(sql, read="trino", write="duckdb")
        return QueryResult(
            [], [[None if v is None else str(v) for v in r] for r in db.sql(duck).fetchall()], 0
        )

    return run


def test_a_label_of_three_meanings_is_told_apart_by_measurement():
    events = table(
        "dw.pays",
        [
            column("base_dt", "string", "time", partition_key=True),
            column("uid", "string", "identifier"),
        ],
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": NEWEST.isoformat()},
    )
    metrics = [
        metric("payers", "uid", table_id="dw.pays"),
        metric("paid_to_date", "uid", [Filter(column="paid_total", op=">", value="0")]),
        metric("paid_that_day", "uid", [Filter(column="paid_today", op=">", value="0")]),
        metric("users", "uid"),  # a day's population
    ]
    known = snapshot([USERS, events], [], metrics)
    run = query_on(known, {"dw.users": rows_over(8), "dw.pays": []})
    measured, _ = measure_semantics(known, lambda _cap: run, BUDGET, {})
    said = {m.name: m.time_semantics for m in measured.metrics}
    assert said == {
        "payers": "event",
        "paid_to_date": "cumulative",
        "paid_that_day": "state",
        "users": "state",
    }


def test_too_few_days_or_no_counted_key_is_unknown_not_guessed():
    metrics = [metric("paid_to_date", "uid", [Filter(column="paid_total", op=">", value="0")])]
    known = snapshot([USERS], [], metrics)
    run = query_on(known, {"dw.users": rows_over(2)})
    one_pair, _ = measure_semantics(known, lambda _cap: run, BUDGET, {})
    assert one_pair.metrics[0].time_semantics == "unknown"
    unkeyed = USERS.model_copy(update={"key_verified": False})
    assert movement_query(unkeyed, ["paid_total"]) is None


def test_the_movement_query_reads_the_newest_days_by_their_values():
    sql = movement_query(USERS, ["paid_total"])
    # Seven pairs: the newest day and the seven before it, no other.
    assert "'2026-07-29'" in sql and "'2026-07-22'" in sql and "'2026-07-21'" not in sql


def test_the_table_is_read_once_each_day_against_the_day_before_it_holds():
    """Each entity's value against its own the day before, from one read of the newest
    days (not the table joined to itself, twice the partitions): an entity the day
    before did not hold is not compared."""
    tree = sqlglot.parse_one(movement_query(USERS, ["paid_total"]), read="trino")
    assert [t.name for t in tree.find_all(sqlglot.exp.Table)] == ["users"]
    gap = [
        r
        for r in rows_over(8)
        if not (r[1] == "u1" and r[0] == (NEWEST - timedelta(days=3)).isoformat())
    ]
    known = snapshot(
        [USERS], [], [metric("paid", "uid", [Filter(column="paid_total", op=">", value="0")])]
    )
    whole = query_on(known, {"dw.users": rows_over(8)})(movement_query(USERS, ["paid_total"]))
    holed = query_on(known, {"dw.users": gap})(movement_query(USERS, ["paid_total"]))
    compared = lambda found: sum(int(r[1]) for r in found.rows)  # noqa: E731
    assert compared(whole) - compared(holed) == 2  # its pair into the gap, and out of it


def test_the_movement_queries_are_read_within_the_runs_budget_the_smallest_first():
    """Each query stopped past what the budget has left; one whose bound is more than that
    not run; one that fails or is not run leaves its metrics not measured (a re-analysis
    keeps what was measured before), with its code."""
    from knoria_core.analysis.athena import QueryFailed

    GiB = 1024**3
    small = USERS.model_copy(update={"partition_bytes": GiB})  # at most 8 GiB
    big = USERS.model_copy(update={"id": "dw.big", "name": "big", "partition_bytes": 4 * GiB})
    broken = USERS.model_copy(update={"id": "dw.broken", "name": "broken", "partition_bytes": 1})
    paid = [Filter(column="paid_total", op=">", value="0")]
    metrics = [
        metric("paid", "uid", paid),
        metric("paid", "uid", paid, table_id="dw.big"),
        metric("paid", "uid", paid, table_id="dw.broken"),
    ]
    known = snapshot([small, big, broken], [], metrics)
    rows = query_on(snapshot([USERS], [], metrics[:1]), {"dw.users": rows_over(8)})
    asked = []

    def within(cap):
        def run(sql):
            asked.append(cap)
            if '"broken"' in sql:
                raise QueryFailed("stopped")
            if "CHECKSUM" in sql.upper():  # big's one partition: 3 GiB, 24 for its eight
                return QueryResult([], [], 3 * GiB)
            found = rows(sql)
            return QueryResult(found.columns, found.rows, 3 * GiB)

        return run

    measured, reads = measure_semantics(known, within, 20 * GiB, {})
    said = {r.table: (r.outcome, r.bound_bytes, r.probe_bytes, r.scanned_bytes) for r in reads}
    assert said == {
        "dw.broken": ("semantics.failed", 8, None, None),
        "dw.users": ("measured", 8 * GiB, None, 3 * GiB),
        "dw.big": ("semantics.over_budget", 32 * GiB, 3 * GiB, None),
    }
    assert [r.table for r in reads] == ["dw.broken", "dw.users", "dw.big"]
    # Nothing scanned by the failed one; big's probe within an eighth of what was left.
    assert asked == [20 * GiB, 20 * GiB, 17 * GiB // 8]
    assert {m.table: m.time_semantics for m in measured.metrics} == {
        "dw.users": "cumulative",
        "dw.broken": None,
        "dw.big": None,
    }


def profiled(*columns: tuple[str, list[str]]) -> TableProfile:
    return TableProfile(
        database="dw", table="users", status="profiled",
        columns=[
            ColumnProfile(
                name=name, type="string", non_null=len(values), distinct=len(values),
                values_complete=False, values=[ValueCount(value=v, count=1) for v in values],
            )
            for name, values in columns
        ],
    )  # fmt: skip


def test_a_movement_query_is_bounded_by_the_columns_it_reads_not_the_partitions_whole():
    """The files are read by column: the bound is a partition's rows times the widths of
    the entity and the measured columns, over the newest PAIRS + 1 partitions; the day it
    follows is a partition's own value, in no file. A string is as wide as its longest
    sampled value and its length; one never sampled leaves the partitions whole."""
    GiB = 1024**3
    sized = USERS.model_copy(update={"rows": 1_000_000, "partition_bytes": 4 * GiB})
    uid = profiled(("uid", ["u-1", "u-123456"]))  # 8 bytes at most
    # (uid 8 + 4) + paid_total 8, for each of 8 partitions' million rows.
    assert upper_bound(sized, ["paid_total"], uid) == 8 * 1_000_000 * (12 + 8)
    # Never more than the partitions whole, nor known without the string's width.
    assert upper_bound(sized.model_copy(update={"rows": 10**12}), ["paid_total"], uid) == 32 * GiB
    assert upper_bound(sized, ["paid_total"], None) == 32 * GiB
    assert upper_bound(sized.model_copy(update={"rows": None}), ["paid_total"], uid) == 32 * GiB


def test_a_table_whose_partitions_are_over_the_budget_is_measured_by_what_it_reads():
    """A snapshot of wide partitions whose few read columns fit the budget is measured, no
    query stopped and no partition read first: the bound read before it decides it."""
    GiB = 1024**3
    wide = USERS.model_copy(update={"rows": 3, "partition_bytes": 30 * GiB})  # 240 GiB whole
    known = snapshot(
        [wide], [], [metric("paid", "uid", [Filter(column="paid_total", op=">", value="0")])]
    )
    rows = query_on(known, {"dw.users": rows_over(8)})
    asked: list[str] = []

    def within(_cap):
        return lambda sql: asked.append(sql) or rows(sql)

    measured, [read] = measure_semantics(
        known, within, 20 * GiB, {"dw.users": profiled(("uid", ["u0", "u1", "u2"]))}
    )
    assert (read.outcome, read.bound_bytes, read.probe_bytes) == ("measured", 8 * 3 * 14, None)
    assert measured.metrics[0].time_semantics == "cumulative"
    assert not any("CHECKSUM" in sql.upper() for sql in asked)


def test_a_bound_past_the_budget_is_read_on_one_partition_first_and_run_only_if_it_fits():
    """Its bound not known but as the partitions whole, over the budget: one partition of
    the columns it reads is read first, within an eighth of what is left, and the query is
    run if twice eight times that fits what is left after it (one partition read the full
    query short by more than half, 2026-10-04); else not, its probe's bytes said, and a
    probe stopped at its cap is counted for what it scanned."""
    from knoria_core.analysis.athena import ScanStopped

    GiB = 1024**3
    wide = USERS.model_copy(update={"rows": 3, "partition_bytes": 30 * GiB})  # 240 GiB whole
    known = snapshot(
        [wide], [], [metric("paid", "uid", [Filter(column="paid_total", op=">", value="0")])]
    )
    rows = query_on(known, {"dw.users": rows_over(8)})

    def probed(one, stopped=False):
        caps = []

        def within(cap):
            def run(sql):
                caps.append(cap)
                if "CHECKSUM" not in sql.upper():
                    found = rows(sql)
                    return QueryResult(found.columns, found.rows, 6 * GiB)
                if stopped:
                    raise ScanStopped("stopped", one)
                return QueryResult([], [], one)

            return run

        measured, [read] = measure_semantics(known, within, 20 * GiB, {})
        return measured.metrics[0].time_semantics, read, caps

    # One partition took 1 GiB: twice eight fit the 19 left, and it is measured.
    found, read, caps = probed(1 * GiB)
    assert (found, read.outcome, read.probe_bytes, read.scanned_bytes) == (
        "cumulative", "measured", 1 * GiB, 6 * GiB,
    )  # fmt: skip
    assert caps == [20 * GiB // 8, 19 * GiB]
    # 1.5 GiB: eight fit the 18.5 left, twice eight do not; not run, said.
    found, read, caps = probed(3 * GiB // 2)
    assert (found, read.outcome, read.probe_bytes) == (None, "semantics.over_budget", 3 * GiB // 2)
    assert caps == [20 * GiB // 8]
    # 3 GiB: 24 do not fit the 17 left; not run, the probe's bytes said.
    found, read, caps = probed(3 * GiB)
    assert (found, read.outcome, read.probe_bytes) == (None, "semantics.over_budget", 3 * GiB)
    assert caps == [20 * GiB // 8]
    # Stopped at its cap: past an eighth already, not run, what it scanned counted.
    found, read, _ = probed(20 * GiB // 8 + 1, stopped=True)
    assert (found, read.outcome, read.probe_bytes) == (
        None, "semantics.over_budget", 20 * GiB // 8 + 1,
    )  # fmt: skip


def test_a_probe_reads_the_movement_s_columns_on_its_newest_day_alone():
    tree = sqlglot.parse_one(probe_query(USERS, ["paid_total"]), read="trino")
    assert [t.name for t in tree.find_all(sqlglot.exp.Table)] == ["users"]
    read = {c.name for c in tree.find_all(sqlglot.exp.Column)}
    assert read == {"uid", "paid_total", "base_dt"}
    assert "'2026-07-29'" in tree.sql("trino") and "'2026-07-28'" not in tree.sql("trino")


def test_a_table_whose_widths_overstate_is_bounded_and_measured_by_its_column_bytes():
    """The profile measured each column's compressed bytes in one partition: the bound is
    those of the columns read, over the newest PAIRS + 1 partitions, not rows times
    widths. A table the widths put past the budget is then measured."""
    GiB = 1024**3
    wide = USERS.model_copy(update={"rows": 10**9, "partition_bytes": 30 * GiB})
    known = snapshot(
        [wide], [], [metric("paid", "uid", [Filter(column="paid_total", op=">", value="0")])]
    )
    rows = query_on(known, {"dw.users": rows_over(8)})
    measured_bytes = profiled(("uid", ["u0", "u1", "u2"])).model_copy(
        update={"column_bytes": {"uid": 40 * 1024**2, "paid_total": 20 * 1024**2}}
    )
    by_widths = upper_bound(wide, ["paid_total"], profiled(("uid", ["u0", "u1", "u2"])))
    assert by_widths is not None and by_widths > 20 * GiB
    assert upper_bound(wide, ["paid_total"], measured_bytes) == 8 * 60 * 1024**2
    # A column not measured: the widths, as before.
    part = measured_bytes.model_copy(update={"column_bytes": {"uid": 40 * 1024**2}})
    assert upper_bound(wide, ["paid_total"], part) == by_widths

    measured, [read] = measure_semantics(
        known, lambda _cap: rows, 20 * GiB, {"dw.users": measured_bytes}
    )
    assert (read.outcome, read.bound_bytes, read.probe_bytes) == (
        "measured",
        8 * 60 * 1024**2,
        None,
    )
    assert measured.metrics[0].time_semantics == "cumulative"


def test_a_bound_that_understates_never_spends_past_the_budget():
    """Column bytes can understate (the files not read may hold more of a column): the
    bound lets the read start, and the read is stopped past what the budget has left,
    charged what it scanned. Spend stays within the budget."""
    from knoria_core.analysis.athena import ScanStopped

    GiB = 1024**3
    wide = USERS.model_copy(update={"rows": 10**9, "partition_bytes": 30 * GiB})
    known = snapshot(
        [wide], [], [metric("paid", "uid", [Filter(column="paid_total", op=">", value="0")])]
    )
    small = profiled(("uid", ["u0"])).model_copy(
        update={"column_bytes": {"uid": 1024**2, "paid_total": 1024**2}}
    )
    spent: list[int] = []

    def within(cap):
        def run(_sql):
            actual = 5 * GiB  # what the read really scans
            if actual > cap:
                spent.append(cap)
                raise ScanStopped("past its cap", cap)
            spent.append(actual)
            raise AssertionError("not reached")

        return run

    _, [read] = measure_semantics(known, within, 2 * GiB, {"dw.users": small})
    assert read.outcome == "semantics.failed" and read.scanned_bytes == 2 * GiB
    assert sum(spent) <= 2 * GiB
