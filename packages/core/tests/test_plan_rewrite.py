"""rewrite (COMPILER-DESIGN.md §2.5): a lookback's two readings of one table are one scan
where that computes the same, and each rewrite answers as the plan without it."""

import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import sqlglot
from sqlglot import exp

from knoria_core.knowledge.model import PartitionLag
from knoria_core.query.plan import compile_plan
from knoria_core.query.plan.nodes import Combine, Filter, InPeriod, walk
from knoria_core.query.plan.rewrite import shared
from knoria_core.query.spec import Dimension, Measure, Period

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_derived import (
    KIND,
    KNOWN,
    ROWS_OF,
    TAKEN,
    TOTAL,
    T,
    answer,
    derived,
    month,
    spec,
)
from test_query_semantics import column as col
from test_query_semantics import snapshot, table


def scans(sql: str) -> int:
    return sum(1 for t in sqlglot.parse_one(sql, dialect="trino").find_all(exp.Table) if t.db)


def both(asked, rows=ROWS_OF, knowledge=KNOWN):
    on, off = (answer(asked, rows, knowledge, rewrite) for rewrite in (True, False))
    assert on == off
    return compile_plan(knowledge, asked, today_is=T), compile_plan(
        knowledge, asked, today_is=T, rewrite=False
    )


def test_a_lookback_by_month_is_one_scan_of_its_table_read_once():
    asked = spec([TOTAL, derived("share"), derived("previous")], [month(), KIND])
    on, off = both(asked)
    assert (scans(on.sql), scans(off.sql)) == (1, 2)
    assert len(on.sql) < len(off.sql)
    assert not [n for n in walk(on.plan) if isinstance(n, Combine)]
    # The one scan reads from the first bucket read back to the question's end.
    [ranged] = [
        n.predicate
        for n in walk(on.plan)
        if isinstance(n, Filter) and isinstance(n.predicate, InPeriod)
    ]
    assert (ranged.start, ranged.end) == (date(2026, 1, 1), date(2026, 3, 31))


def test_a_period_starting_inside_a_bucket_keeps_its_two_scans():
    # The first bucket of the question is read from the 15th: one scan would read its
    # first half too.
    mid = Period(start=date(2026, 2, 15), end=date(2026, 3, 31))
    asked = spec([TOTAL, derived("previous")], [month(), KIND], period=mid)
    on, _ = both(asked)
    assert [n for n in walk(on.plan) if isinstance(n, Combine)]


def test_partitions_pruned_by_another_date_keep_their_two_scans():
    # Partitions read for a period on the event date: widened, they would admit rows of
    # the question's days in partitions neither reading reads.
    logged = table(
        "x.logged",
        [
            col("base_dt", "string", "time", partition_key=True),
            col("day", "date", "time"),
            col("amount", "double", "measure"),
        ],
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-03-31"},
        # Measured (a date never measured reads every partition, pruned by nothing).
        partition_lag={
            "day": PartitionLag(
                min_days=0, max_days=1, first="2026-03-18", last="2026-03-31", rows=9
            )
        },
    )
    knowledge = snapshot([logged, TAKEN])
    amount = Measure(table="x.logged", aggregation="sum", column="amount", label="합")
    by_month = Dimension(table="x.logged", column="day", label="월", time_grain="month")
    asked = spec([amount, derived("previous")], [by_month])
    rows = {
        "x.logged": [("2026-01-31", date(2026, 2, 1), 5.0), ("2026-02-01", date(2026, 2, 1), 1.0)]
    }
    on, _ = both(asked, rows, knowledge)
    [combine] = [n for n in walk(on.plan) if isinstance(n, Combine)]
    assert shared(combine) is None


def test_two_parts_that_differ_but_for_their_periods_are_not_shared():
    asked = spec([TOTAL, derived("previous")], [month(), KIND])
    off = compile_plan(KNOWN, asked, today_is=T, rewrite=False)
    [combine] = [n for n in walk(off.plan) if isinstance(n, Combine)]
    assert shared(combine) is not None
    question, earlier = combine.parts
    grouped = earlier.input
    relabelled = replace(grouped, grain=(grouped.grain[0], replace(grouped.grain[1], label="x")))
    other = replace(earlier, input=relabelled)
    assert shared(replace(combine, parts=(question, other))) is None
