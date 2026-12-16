"""The first and the newest day a table holds, as the knowledge says: its dated partition's,
else its time column's measured oldest and newest. One reading for the compiler and what it
says of a bucket the data does not cover (D6)."""

import re
from collections.abc import Iterable
from datetime import date

from core.knowledge.model import MetricKnowledge, TableKnowledge
from core.knowledge.time_sense import record_keeping

_ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_COMPACT_DAY = re.compile(r"^\d{8}$")


def day_of(text: str) -> date | None:
    """A partition value or a measured date as its day: 2026-07-01 (a time after it or
    not) or 20260701 (or 20260701123000); else None, a day no calendar has too
    (00000000, 2026-13-01: a dictionary's placeholder, measured as its oldest day, would
    crash a plan)."""
    try:
        if _ISO_DAY.match(text[:10]) and (len(text) == 10 or not text[10:11].isdigit()):
            return date.fromisoformat(text[:10])
        if _COMPACT_DAY.match(text[:8]) and (len(text) in (8, 14)):
            return date(int(text[:4]), int(text[4:6]), int(text[6:8]))
    except ValueError:
        return None
    return None


def newest_day(table: TableKnowledge) -> date | None:
    """The newest day the table holds: its dated partition's, or its time column's."""
    if table._month_clock_hidden:
        return None
    for key in table.temporal_partition_keys:
        found = day_of(table.latest_partition.get(key, ""))
        if found:
            return found
    return day_of(table.newest_date) if table.newest_date else None


def earliest_day(table: TableKnowledge) -> date | None:
    """The first day the table holds: its first dated partition's, or its time column's
    oldest (measured with its newest), when known."""
    if table._month_clock_hidden:
        return None
    for key in table.temporal_partition_keys:
        found = day_of(table.earliest_partition.get(key, ""))
        if found:
            return found
    return day_of(table.earliest_date) if table.earliest_date else None


def covered_from(table: TableKnowledge, beside: list[TableKnowledge]) -> date | None:
    """With no period, the first day of `table`'s data where a bucket of the calendar its
    figure shares with tables `beside` can come before it: one of them starts earlier, or
    its first day is not known. None: no bucket can (D6)."""
    first = earliest_day(table)
    if first is None:
        return None
    for other in beside:
        theirs = earliest_day(other)
        if theirs is None or theirs < first:
            return first
    return None


def clock_column(metrics: Iterable[MetricKnowledge], table: TableKnowledge) -> str | None:
    """The column a table's newest and first day (newest_date, earliest_date) are measured
    on when it has no dated partition (application/questions/newest_data.py): the time
    column of its valid metrics (the last one's, as measured), else its first time
    column. The one axis its cover is of: a range on another date of its rows is no period
    of its data."""
    timed = None
    for m in metrics:
        if (
            m.table == table.id
            and m.time_column
            and not record_keeping(table, m.time_column)
            and m.status == "valid"
        ):
            timed = m.time_column
    return timed or next(
        (c.name for c in table.columns if c.role == "time" and c.time_sense != "record_keeping"),
        None,
    )
