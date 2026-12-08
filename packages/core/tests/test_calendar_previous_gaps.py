"""D9 excludes a bucket; public QuerySpec windows read surviving time-ordered rows."""

from datetime import date

import pytest

from core.query.spec import Condition, Derived, Dimension, Measure, Period, QuerySpec
from packages.core.tests.test_query_semantics import column, snapshot, table


def fixture():
    events = table(
        "d.events",
        [column("day", "date", "time"), column("id", "string", "identifier")],
        earliest_date="2026-06-01",
        newest_date="2026-08-31",
    )
    known = snapshot([events])
    counts = {20: 3, 21: 1, 22: 2, 23: 3, 24: 4, 25: 5, 26: 6, 27: 7}
    rows = {
        events.id: [
            (date(2026, 7, day), f"event-{day}-{i}")
            for day, count in counts.items()
            for i in range(count)
        ]
    }
    asked = QuerySpec(
        answerable=True,
        measures=[
            Measure(table=events.id, aggregation="count", label="count"),
            Measure(label="previous", derive=Derived(op="previous", of=0)),
            Measure(label="change", derive=Derived(op="change_rate", of=0)),
        ],
        dimensions=[Dimension(table=events.id, column="day", label="day", time_grain="day")],
        filters=[Condition(table=events.id, column="day", op="!=", value="2026-07-24")],
        period=Period(start=date(2026, 7, 21), end=date(2026, 7, 27)),
    )
    return known, asked, rows


@pytest.mark.parametrize("rewrite", [True, False])
def test_previous_and_change_rate_read_the_previous_surviving_row(monkeypatch, rewrite):
    from oracle import engine

    monkeypatch.setattr(engine, "REWRITE", rewrite)
    known, asked, rows = fixture()
    out = engine.differ(known, asked, rows)
    assert out.kind == "match", out.detail
    got = {row[0].day: row[1:] for row in out.actual}
    assert 24 not in got
    assert got[25][0:2] == (5, 3)
    assert got[25][2] == pytest.approx(2 / 3)
    assert got[22] == (2, 1, 1.0)
    assert got[26][0:2] == (6, 5)
    assert got[26][2] == pytest.approx(0.2)
    assert "DATE_DIFF" not in out.sql.upper()


def test_no_date_exclusion_keeps_the_existing_window_sql_and_values():
    from oracle.engine import differ

    known, asked, rows = fixture()
    asked.filters = []
    out = differ(known, asked, rows)
    assert out.kind == "match", out.detail
    got = {row[0].day: row[1:] for row in out.actual}
    assert got[25] == (5, 4, 0.25)
    assert "DATE_DIFF" not in out.sql.upper()


def test_a_filtered_out_padding_week_is_not_an_invented_zero():
    from oracle.engine import differ

    known, asked, rows = fixture()
    asked.dimensions[0].time_grain = "week"
    asked.dimensions[0].fill = True  # the padding week a row only asked to fill (empty.zero)
    asked.period = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    asked.filters = [Condition(table="d.events", column="day", op=">=", value="2026-07-05")]
    out = differ(known, asked, rows)
    assert out.kind == "match", out.detail
    first = next(row for row in out.actual if row[0] == date(2026, 6, 29))
    assert first[1:] == (0, None, None)


def test_moving_average_counts_surviving_rows_not_excluded_zero_buckets():
    from oracle.engine import differ

    known, asked, rows = fixture()
    asked.measures = [
        asked.measures[0],
        Measure(label="two rows", derive=Derived(op="moving_average", of=0, periods=2)),
    ]
    out = differ(known, asked, rows)
    assert out.kind == "match", out.detail
    got = {row[0].day: row[1:] for row in out.actual}
    assert got[25] == (5, 4.0)  # previous surviving row is July 23: (3 + 5) / 2
    assert got[26] == (6, 5.5)
    assert 24 not in got


def test_an_unexcluded_empty_day_is_still_a_zero_row_in_the_average():
    from oracle.engine import differ

    known, asked, rows = fixture()
    asked.filters = []
    asked.measures = [
        asked.measures[0],
        Measure(label="two rows", derive=Derived(op="moving_average", of=0, periods=2)),
    ]
    rows["d.events"] = [row for row in rows["d.events"] if row[0].day != 24]
    # Unasked, the empty day is no row (empty.zero, 2026-12-08 user ruling), and the
    # window over the calendar still reads it as 0.
    out = differ(known, asked, rows)
    assert out.kind == "match", out.detail
    got = {row[0].day: row[1:] for row in out.actual}
    assert 24 not in got and got[25] == (5, 2.5)
    asked.dimensions[0].fill = True
    out = differ(known, asked, rows)
    assert out.kind == "match", out.detail
    got = {row[0].day: row[1:] for row in out.actual}
    assert got[24][0] == 0
    assert got[25] == (5, 2.5)
