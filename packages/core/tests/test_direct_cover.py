"""The SQL the model writes says what the data holds of the days it asks, as the other paths
say it (knowledge.sql.coverage): a month whose data ends before it does is answered for the
days held and said so, never refused (2026-10-05, two July cases Direct refused 3/3)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_scan_estimate import SALES, SNAPSHOT

from core.query.direct import covered_said
from core.query.notes import note

TO_29 = SNAPSHOT.model_copy(
    update={"tables": [SALES.model_copy(update={"latest_partition": {"dt": "2026-07-29"}})]}
)


def _said(where: str) -> list:
    return covered_said(TO_29, f"SELECT SUM(t0.amt) FROM dw.sales AS t0 WHERE {where}")


def test_a_month_past_the_data_s_newest_day_is_said_to_be_of_the_days_held():
    july = note("period.covered_until", start="2026-07-01", newest="2026-07-29")
    assert _said("t0.dt >= '2026-07-01' AND t0.dt < '2026-08-01'") == [july]
    assert _said("t0.dt BETWEEN '2026-07-01' AND '2026-07-31'") == [july]
    assert july.text == "데이터가 2026-07-29까지만 있어 2026-07-01~2026-07-29의 값입니다."


def test_days_the_data_holds_say_nothing_and_days_after_it_say_none_yet():
    assert _said("t0.dt BETWEEN '2026-07-01' AND '2026-07-20'") == []
    assert [n.code for n in _said("t0.dt >= '2026-08-01' AND t0.dt < '2026-09-01'")] == [
        "period.no_data"
    ]
    # A bound not read (a function of the key) says nothing rather than a wrong day.
    assert _said("substr(t0.dt, 1, 7) = '2026-07'") == []


def test_a_table_with_no_measured_columns_says_it_too():
    """Most tables' reads are unmeasured (no column_bytes): their days are read the same
    (2026-10-05: every live table was, so the note had said nothing there)."""
    bare = SALES.model_copy(
        update={"column_bytes": {}, "scan_floor": None, "latest_partition": {"dt": "2026-07-29"}}
    )
    snap = SNAPSHOT.model_copy(update={"tables": [bare]})
    sql = "SELECT SUM(t0.amt) FROM dw.sales AS t0 WHERE t0.dt BETWEEN '2026-07-01' AND '2026-07-31'"
    assert covered_said(snap, sql) == [
        note("period.covered_until", start="2026-07-01", newest="2026-07-29")
    ]


def test_days_before_the_data_s_first_day_say_none_there():
    """A period wholly before the first partition is no data, not a 0 (period.no_data_before);
    one reaching into the data says nothing of its start."""
    held = SALES.model_copy(
        update={
            "latest_partition": {"dt": "2026-07-29"},
            "earliest_partition": {"dt": "2026-07-02"},
        }
    )
    snap = SNAPSHOT.model_copy(update={"tables": [held]})

    def said(where: str) -> list:
        return covered_said(snap, f"SELECT SUM(t0.amt) FROM dw.sales AS t0 WHERE {where}")

    assert said("t0.dt BETWEEN '2026-06-01' AND '2026-06-30'") == [
        note("period.no_data_before", earliest="2026-07-02", start="2026-06-01", end="2026-06-30")
    ]
    assert said("t0.dt BETWEEN '2026-06-01' AND '2026-07-10'") == []
