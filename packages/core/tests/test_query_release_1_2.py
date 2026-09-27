"""Release 1.2: the definitions of COMPILER-DESIGN.md §2.1 and §2.3 phase 1 still answered
with other numbers, run on rows over synthetic knowledge. A moving average over periods
the data does not cover, a snapshot's periods on another table's axis, a metric's own date
beside a breakdown by the partition key, the time axis of figures met across tables, the
periods before a table's first partition, and specs that ask what cannot be counted.
"""

import sys
from datetime import date
from pathlib import Path

from knoria_core.query.spec import (
    Derived,
    Dimension,
    Measure,
    Period,
    QuerySpec,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, run, snapshot, table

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
