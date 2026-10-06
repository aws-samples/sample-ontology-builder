"""What a metric's number is in time, measured from how its column moves per entity
across consecutive days: never down and growing for some, a total to date; down as well,
a day's state; too still, or too few days, unknown."""

from datetime import date, timedelta

import pytest
import sqlglot
from test_query_semantics import column, loaded, snapshot, table

from knoria_core.analysis.athena import QueryResult
from knoria_core.analysis.interpret import Filter
from knoria_core.knowledge.model import MetricKnowledge
from knoria_core.knowledge.semantics import (
    PairCount,
    classify,
    measure_semantics,
    movement_query,
)
from knoria_core.query.scan_estimate import upper_bound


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
        partition_bytes=1024**2,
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
    measured, _ = measure_semantics(known, lambda _cap: run, BUDGET)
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
    one_pair, _ = measure_semantics(known, lambda _cap: run, BUDGET)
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
    """Each query starts only when its bound fits what the budget has left, stopped past
    what is left as a backstop; one whose bound is past it is not started; one that fails
    or is not run leaves its metrics not measured (a re-analysis keeps what was measured
    before), with its code."""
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
            if '"big"' in sql:
                raise AssertionError("not started")
            found = rows(sql)
            return QueryResult(found.columns, found.rows, 3 * GiB)

        return run

    measured, reads = measure_semantics(known, within, 20 * GiB)
    said = {r.table: (r.outcome, r.bound_bytes, r.scanned_bytes) for r in reads}
    assert said == {
        "dw.broken": ("semantics.failed", 8, None),
        "dw.users": ("measured", 8 * GiB, 3 * GiB),
        "dw.big": ("semantics.over_budget", 32 * GiB, None),
    }
    assert [r.table for r in reads] == ["dw.broken", "dw.users", "dw.big"]
    # Nothing scanned by the failed one; big's 32 GiB past the 17 left, never asked.
    assert asked == [20 * GiB, 20 * GiB]
    assert {m.table: m.time_semantics for m in measured.metrics} == {
        "dw.users": "cumulative",
        "dw.broken": None,
        "dw.big": None,
    }


def test_a_movement_query_is_bounded_by_its_newest_partitions_whole_never_its_columns():
    """The engine reads a columnar file by more than its columns (an ORC stripe under 8 MiB
    whole, reads less than 1 MiB apart merged): a read scanned 10.2 times its columns'
    bound on a warehouse, 2026-10-05. The bound is the newest PAIRS + 1 partitions whole,
    whatever columns it reads or the profile measured; unknown without a partition size."""
    GiB = 1024**3
    sized = USERS.model_copy(update={"rows": 1_000_000, "partition_bytes": 4 * GiB})

    def bound(table):
        return upper_bound(snapshot([table], [], []), movement_query(table, ["paid_total"]))

    assert bound(sized) == 8 * 4 * GiB
    measured = sized.model_copy(update={"column_bytes": {"uid": 1024, "paid_total": 1024}})
    assert bound(measured) == 8 * 4 * GiB
    assert bound(sized.model_copy(update={"partition_bytes": None})) is None


def test_a_bound_past_what_is_left_or_not_known_is_not_started():
    """Athena's stop is polled and a wide scan's count jumps: a stopped query had read 6 to
    30 times its cap by then (2 GB cap, 64.7 GB billed; 2026-10-06). A read whose bound
    does not fit what is left is not asked of the engine at all, coded; nor is one whose
    bound is not known."""
    GiB = 1024**3
    wide = USERS.model_copy(update={"rows": 3, "partition_bytes": 30 * GiB})  # 240 GiB whole
    paid = [metric("paid", "uid", [Filter(column="paid_total", op=">", value="0")])]

    def within(cap):
        raise AssertionError("not started")

    measured, [read] = measure_semantics(snapshot([wide], [], paid), within, 20 * GiB)
    assert (read.outcome, read.bound_bytes, read.scanned_bytes) == (
        "semantics.over_budget", 240 * GiB, None,
    )  # fmt: skip
    assert measured.metrics[0].time_semantics is None
    unsized = wide.model_copy(update={"partition_bytes": None})
    _, [read] = measure_semantics(snapshot([unsized], [], paid), within, 10**15)
    assert (read.outcome, read.bound_bytes) == ("semantics.unbounded", None)


def test_a_read_that_scans_past_its_bound_is_stopped_at_what_is_left_and_charged():
    """The cap is the backstop: a read whose bound fit but which scans more is stopped
    past what the budget has left, charged what it scanned, and the next is held."""
    from knoria_core.analysis.athena import ScanStopped

    GiB = 1024**3
    sized = USERS.model_copy(update={"rows": 10**9, "partition_bytes": GiB // 8})  # 1 GiB
    other = sized.model_copy(update={"id": "dw.other", "name": "other"})
    paid = [Filter(column="paid_total", op=">", value="0")]
    known = snapshot(
        [sized, other],
        [],
        [metric("paid", "uid", paid), metric("paid", "uid", paid, table_id="dw.other")],
    )
    caps: list[int] = []

    def within(cap):
        def run(_sql):
            caps.append(cap)
            raise ScanStopped("past its cap", cap + GiB // 2)  # what it really scanned

        return run

    _, reads = measure_semantics(known, within, 2 * GiB)
    assert [(r.outcome, r.scanned_bytes) for r in reads] == [
        ("semantics.failed", 2 * GiB + GiB // 2), ("semantics.over_budget", None),
    ]  # fmt: skip
    assert caps == [2 * GiB]


def test_a_stopped_read_is_charged_what_athena_billed_once_it_ended_not_what_the_stop_saw():
    """2026-10-06: a wide scan's count jumps past its cap and goes on past the stop (15.5 GB
    seen at a 5 GB cap's stop, 66.0 GB billed). The read is run through run_query's own
    stop, on an engine that reads on after it: its record and the budget say the bill."""
    from knoria_core.analysis.athena import AthenaTarget, run_query

    GiB = 1024**3

    class Wide:
        """Reads 3 GiB a look; once stopped, two looks more, then says it was cancelled."""

        def __init__(self):
            self.looks, self.stopped_at = 0, None

        def start_query_execution(self, **_):
            return {"QueryExecutionId": "q"}

        def stop_query_execution(self, QueryExecutionId):
            self.stopped_at = self.looks

        def get_query_execution(self, QueryExecutionId):
            self.looks += 1
            ended = self.stopped_at is not None and self.looks >= self.stopped_at + 2
            return {
                "QueryExecution": {
                    "Status": {"State": "CANCELLED" if ended else "RUNNING"},
                    "Statistics": {"DataScannedInBytes": self.looks * 3 * GiB},
                }
            }

    engine = Wide()
    session = type("S", (), {"client": lambda self, name: engine})()
    target = AthenaTarget(workgroup="w", output_location="s3://r/")
    # Its bound (eight partitions of 256 MiB) fits the 2 GiB; it scans far past it.
    sized = USERS.model_copy(update={"rows": 10**9, "partition_bytes": GiB // 4})
    known = snapshot(
        [sized], [], [metric("paid", "uid", [Filter(column="paid_total", op=">", value="0")])]
    )

    def within(cap):
        return lambda sql: run_query(session, target, sql, poll_s=0, max_scanned_bytes=cap)

    _, [read] = measure_semantics(known, within, 2 * GiB)
    # Its cap was 2 GiB; it was seen at 3 GiB, and billed 9 GiB once it ended.
    assert (read.outcome, read.scanned_bytes) == ("semantics.failed", 9 * GiB)


def test_a_read_that_failed_after_reading_is_charged_what_it_scanned():
    from knoria_core.analysis.athena import QueryFailed

    GiB = 1024**3
    known = snapshot(
        [USERS], [], [metric("paid", "uid", [Filter(column="paid_total", op=">", value="0")])]
    )

    def within(cap):
        def run(_sql):
            raise QueryFailed("HIVE_BAD_DATA: Malformed ORC file", scanned_bytes=GiB)

        return run

    _, [read] = measure_semantics(known, within, 2 * GiB)
    assert (read.outcome, read.scanned_bytes) == ("semantics.failed", GiB)
