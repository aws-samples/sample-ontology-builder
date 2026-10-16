"""A day the knowledge writes that no calendar has (00000000, 0000-01-01, 2026-02-30): a
dictionary's placeholder measured as its oldest day, a partition of a sentinel value. Read
as a day not known, never raised: on 2026-10-16 one crashed a question's plan (plan.crash,
"year must be in 1..9999, not 0", resolve_tables.bound_table -> days.earliest_day)."""

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, table

from core.knowledge.days import day_of, earliest_day, newest_day

IMPOSSIBLE = [
    "00000000",
    "0000-01-01",
    "0000-00-00",
    "20261301",
    "2026-13-01",
    "20260230",
    "2026-02-30",
    "2026-02-30 12:00:00",
    "20260230123000",
    "99999999",
]


@pytest.mark.parametrize("text", IMPOSSIBLE)
def test_a_day_no_calendar_has_is_no_day(text):
    assert day_of(text) is None


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("2026-07-01", date(2026, 7, 1)),
        ("2026-07-01 23:59:59", date(2026, 7, 1)),
        ("2026-07-01T00:00:00", date(2026, 7, 1)),
        ("20260701", date(2026, 7, 1)),
        ("20260701123000", date(2026, 7, 1)),
        ("0001-01-01", date(1, 1, 1)),
        ("99991231", date(9999, 12, 31)),
    ],
)
def test_a_day_as_written_is_read(text, day):
    assert day_of(text) == day


@pytest.mark.parametrize("text", ["", "2026-07", "202607", "2026070", "2026-07-011", "x"])
def test_another_form_is_no_day(text):
    assert day_of(text) is None


def _dated(earliest: str, latest: str) -> object:
    return table(
        "meta.codes",
        [column("dt", "string", "time", partition_key=True), column("cd", "string", "code")],
        role="dimension",
        temporal_partition_keys=["dt"],
        earliest_partition={"dt": earliest},
        latest_partition={"dt": latest},
    )


def _undated(earliest: str, newest: str) -> object:
    return table(
        "meta.codes",
        [column("valid_from", "string", "time"), column("cd", "string", "code")],
        role="dimension",
        earliest_date=earliest,
        newest_date=newest,
    )


@pytest.mark.parametrize("bad", ["00000000", "0000-01-01", "2026-02-30"])
def test_a_table_s_first_or_newest_day_no_calendar_has_is_not_known(bad):
    assert earliest_day(_dated(bad, "2026-07-29")) is None
    assert newest_day(_dated("2026-01-01", bad)) is None
    assert earliest_day(_undated(bad, "2026-03-31")) is None
    assert newest_day(_undated("2026-01-01", bad)) is None
    # The other end, a day, is still read.
    assert newest_day(_undated(bad, "2026-03-31")) == date(2026, 3, 31)
    assert earliest_day(_dated("2026-01-01", bad)) == date(2026, 1, 1)


@pytest.mark.parametrize("bad", ["00000000", "0000-01-01", "2026-02-30"])
def test_every_builder_of_a_day_from_the_knowledge_reads_one_no_calendar_has_as_none(bad):
    """The other places a day is built from what the knowledge writes, each its own reader
    (link's partition days, the calendar's cover, the semantics' and discriminator's
    newest days): none raises."""
    from core.analysis.link_dates import _day as link_day
    from core.knowledge import discriminator, semantics
    from core.knowledge.sql import _day as cover_day
    from core.query.plan.resolve_tables import bound_table

    assert link_day(bad) is None
    assert cover_day(bad) is None
    assert semantics._days(_dated("2026-01-01", bad)) is None
    assert discriminator._days(_dated("2026-01-01", bad)) is None
    read = bound_table(_undated(bad, bad))
    assert (read.earliest, read.newest) == (None, None)
