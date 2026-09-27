"""Release 1.2: the definitions of COMPILER-DESIGN.md §2.1 and §2.3 phase 1 still answered
with other numbers, run on rows over synthetic knowledge. A moving average over periods
the data does not cover, a snapshot's periods on another table's axis, a metric's own date
beside a breakdown by the partition key, the time axis of figures met across tables, the
periods before a table's first partition, and specs that ask what cannot be counted.
"""

import sys
from datetime import date
from pathlib import Path

from knoria_core.knowledge.model import MetricKnowledge
from knoria_core.query.spec import (
    Derived,
    Dimension,
    Measure,
    Period,
    QuerySpec,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, run, snapshot, table

JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))

# A snapshot taken on some days only: a period with no day taken is not covered.
STATES = table(
    "s.states",
    [
        column("taken_on", "string", "time", partition_key=True),
        column("subject_id", "string", "identifier"),
        column("score", "bigint", "measure"),
    ],
    role="snapshot",
    temporal_partition_keys=["taken_on"],
    latest_partition={"taken_on": "2026-08-02"},
    key_columns=["taken_on", "subject_id"],
    key_verified=True,
)


def _averaged(table_id: str, column_: str, periods: int) -> list[Measure]:
    """An average and its moving average of `periods` periods."""
    return [
        Measure(table=table_id, aggregation="avg", column=column_, label="평균"),
        Measure(label="이동 평균", derive=Derived(op="moving_average", of=0, periods=periods)),
    ]


def test_a_moving_average_of_an_average_has_no_value_over_a_period_the_snapshot_was_not_taken():
    spec = QuerySpec(
        answerable=True,
        measures=_averaged("s.states", "score", 2),
        dimensions=[Dimension(table="s.states", column="taken_on", label="월", time_grain="month")],
        period=JULY,
    )
    rows = {"s.states": [("2026-07-01", "a", 4), ("2026-07-01", "b", 2)]}
    # June has no day taken: a window of two months is not whole, whatever July holds.
    assert run(snapshot([STATES]), spec, rows) == [(date(2026, 7, 1), 3.0, None)]


def test_a_moving_average_of_an_average_has_a_value_once_every_period_of_it_is_covered():
    spec = QuerySpec(
        answerable=True,
        measures=_averaged("s.states", "score", 2),
        dimensions=[Dimension(table="s.states", column="taken_on", label="월", time_grain="month")],
        period=JULY,
    )
    rows = {"s.states": [("2026-06-30", "a", 6), ("2026-07-01", "a", 4), ("2026-07-01", "b", 2)]}
    assert run(snapshot([STATES]), spec, rows) == [(date(2026, 7, 1), 3.0, 4.5)]


def test_a_moving_average_of_an_average_past_the_newest_day_has_no_value():
    visits = table(
        "s.visits",
        [column("seen_on", "date", "time"), column("minutes", "double", "measure")],
        newest_date="2026-07-02",
    )
    spec = QuerySpec(
        answerable=True,
        measures=_averaged("s.visits", "minutes", 2),
        dimensions=[
            Dimension(table="s.visits", column="seen_on", label="일", time_grain="day", fill=True)
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 3)),
    )
    rows = {
        "s.visits": [(date(2026, 6, 30), 1.0), (date(2026, 7, 1), 2.0), (date(2026, 7, 2), 4.0)]
    }
    assert run(snapshot([visits]), spec, rows) == [
        (date(2026, 7, 1), 2.0, 1.5),
        (date(2026, 7, 2), 4.0, 3.0),
        # The 3rd is after the newest day: its window is not covered.
        (date(2026, 7, 3), None, None),
    ]


def test_the_first_period_of_a_question_is_covered_by_the_days_taken_within_the_question():
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="s.states", aggregation="count", label="대상"),
            Measure(label="직전", derive=Derived(op="previous", of=0)),
        ],
        dimensions=[
            Dimension(
                table="s.states", column="taken_on", label="월", time_grain="month", fill=True
            )
        ],
        period=Period(start=date(2026, 7, 15), end=date(2026, 8, 31)),
    )
    rows = {"s.states": [("2026-07-01", "a", 1), ("2026-08-02", "a", 1), ("2026-08-02", "b", 1)]}
    # July's day was taken before the question starts: its July is not covered. June,
    # read back whole, has no day either.
    assert run(snapshot([STATES]), spec, rows) == [
        (date(2026, 7, 1), None, None),
        (date(2026, 8, 1), 2, None),
    ]


VISITS = table(
    "s.visits",
    [
        column("seen_on", "date", "time"),
        column("subject_id", "string", "identifier"),
        column("minutes", "double", "measure"),
    ],
)


def test_a_snapshot_on_another_table_s_time_axis_is_covered_by_the_days_it_was_taken():
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="s.visits", aggregation="sum", column="minutes", label="분"),
            Measure(table="s.states", aggregation="count", label="대상"),
            Measure(label="직전", derive=Derived(op="previous", of=1)),
        ],
        dimensions=[
            Dimension(table="s.visits", column="seen_on", label="일", time_grain="day", fill=True)
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 2)),
    )
    rows = {
        "s.visits": [(date(2026, 7, 1), "a", 3.0), (date(2026, 7, 2), "a", 5.0)],
        "s.states": [("2026-07-01", "a", 1)],
    }
    # The 2nd has no day of the snapshot: its count is not known, not 0.
    assert run(snapshot([VISITS, STATES]), spec, rows) == [
        (date(2026, 7, 1), 3.0, 1, None),
        (date(2026, 7, 2), 5.0, None, 1),
    ]


MEMBERS = table(
    "s.members",
    [column("member_id", "string", "identifier"), column("joined_on", "date", "time")],
    role="dimension",
    key_columns=["member_id"],
    key_verified=True,
)
ORDERS = table(
    "s.orders",
    [column("ordered_on", "date", "time"), column("member_id", "string", "identifier")],
    newest_date="2026-07-31",
)
CALLS = table(
    "s.calls",
    [column("called_on", "date", "time"), column("member_id", "string", "identifier")],
    newest_date="2026-07-31",
)


def test_figures_met_across_tables_are_covered_along_their_own_time_axis_not_a_parent_s_date():
    shop = snapshot(
        [MEMBERS, ORDERS, CALLS],
        [
            join("s.orders", "s.members", ("member_id", "member_id")),
            join("s.calls", "s.members", ("member_id", "member_id")),
        ],
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="s.orders", aggregation="count", label="주문"),
            Measure(table="s.calls", aggregation="count", label="문의"),
        ],
        dimensions=[
            Dimension(table="s.members", column="joined_on", label="가입월", time_grain="month"),
            Dimension(table="s.orders", column="ordered_on", label="월", time_grain="month"),
        ],
        period=JULY,
    )
    rows = {"s.members": [("m1", None)], "s.orders": [(date(2026, 7, 1), "m1")], "s.calls": []}
    # July is covered by the calls' data: none of them is 0, whatever the join month is
    # (the parts meet on the month written as text).
    found = [(joined, str(month)[:10], *rest) for joined, month, *rest in run(shop, spec, rows)]
    assert found == [(None, "2026-07-01", 1, 0)]


# Shipments sit in the partition of the day they were paid; a metric counts them by the
# day they shipped.
SHIPMENTS = table(
    "s.shipments",
    [
        column("paid_on", "string", "time", partition_key=True),
        column("shipped_on", "date", "time"),
    ],
    temporal_partition_keys=["paid_on"],
    latest_partition={"paid_on": "2026-07-31"},
)
SHIPPED = MetricKnowledge(
    id="s.shipments.shipped",
    name="shipped",
    label="출고",
    table="s.shipments",
    aggregation="count",
    target_column=None,
    time_column="shipped_on",
)


def test_a_metric_of_its_own_date_is_bucketed_on_it_beside_a_breakdown_by_the_partition_key():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="s.shipments.shipped", label="출고")],
        dimensions=[
            Dimension(table="s.shipments", column="paid_on", label="월", time_grain="month")
        ],
    )
    rows = {"s.shipments": [("2026-06-30", date(2026, 7, 2)), ("2026-07-01", date(2026, 7, 3))]}
    # Both shipped in July, one paid in June: the metric's month is the shipping month.
    found = [
        (str(month)[:10], n)
        for month, n in run(snapshot([SHIPMENTS], metrics=[SHIPPED]), spec, rows)
    ]
    assert found == [("2026-07-01", 2)]
