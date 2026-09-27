"""Days and times however a table writes them: as DATEs and TIMESTAMPs, periods over
them, the partitions a period reads, and periods moved in time."""

import re
from datetime import date, timedelta

from sqlglot import exp

from knoria_core.knowledge.model import TableKnowledge
from knoria_core.knowledge.sql import column_type
from knoria_core.query.spec import Period
from knoria_core.sqltree import cast, fragment, string
from knoria_core.sqltree import column as col


def partition_value(example: str, day: date) -> str:
    """A date as the partition key writes it (2026-07-29, 20260729, 202607)."""
    if re.fullmatch(r"\d{8}", example):
        return day.strftime("%Y%m%d")
    if re.fullmatch(r"\d{6}", example):
        return day.strftime("%Y%m")
    if re.fullmatch(r"\d{4}-\d{2}", example):
        return day.strftime("%Y-%m")
    return day.isoformat()


def within(
    table: TableKnowledge, alias: str, column: str, start: date, end: date
) -> exp.Expression:
    """The rows whose `column` falls in the period, however the column writes days."""
    kind = column_type(table, column).lower()
    ref = col(alias, column)
    if kind.startswith("date"):
        return exp.Between(
            this=ref, low=cast(string(str(start)), "DATE"), high=cast(string(str(end)), "DATE")
        )
    if kind.startswith("timestamp"):
        return fragment(
            ":r >= CAST(:s AS TIMESTAMP) AND :r < CAST(:e AS TIMESTAMP) + INTERVAL '1' DAY",
            r=ref,
            s=string(f"{start} 00:00:00"),
            e=string(f"{end} 00:00:00"),
        )
    # A dated partition compares as it writes days, so that the period prunes it.
    example = table.latest_partition.get(column, "")
    if example and not re.match(r"\d{4}-\d{2}-\d{2}", example):
        return exp.Between(
            this=ref,
            low=string(partition_value(example, start)),
            high=string(partition_value(example, end)),
        )
    if example:
        return exp.Between(
            this=fragment("substr(:r, 1, 10)", r=ref), low=string(str(start)), high=string(str(end))
        )
    # Other text dates and times: read as days, however they are written.
    return exp.Between(
        this=as_day(table, column, ref),
        low=cast(string(str(start)), "DATE"),
        high=cast(string(str(end)), "DATE"),
    )


def partitions_within(table: TableKnowledge, alias: str, key: str, start: date, end: date):
    """The dated partitions a period reads, the key compared as it writes days."""
    example = table.latest_partition.get(key, "")
    return exp.Between(
        this=col(alias, key),
        low=string(partition_value(example, start)),
        high=string(partition_value(example, end)),
    )


def as_day(table: TableKnowledge, column: str, ref: exp.Expression) -> exp.Expression:
    """A date or time column as a DATE, whatever it is written as."""
    kind = column_type(table, column).lower()
    if kind.startswith("date"):
        return ref.copy()
    if kind.startswith("timestamp"):
        return cast(ref, "DATE")
    # Written as text, as 2026-07-01 (a time after it or not) or as 20260701: a value
    # that is neither (a "_" for none) reads as no date.
    if re.fullmatch(r"\d{8}", table.latest_partition.get(column, "")):
        return fragment("try(CAST(date_parse(:r, '%Y%m%d') AS DATE))", r=ref)
    return fragment(
        "coalesce(try(date(substr(CAST(:r AS VARCHAR), 1, 10))), "
        "try(CAST(date_parse(substr(CAST(:r AS VARCHAR), 1, 8), '%Y%m%d') AS DATE)))",
        r=ref,
    )


def as_time(table: TableKnowledge, column: str, ref: exp.Expression) -> exp.Expression:
    """A date or time column as a TIMESTAMP, for differences in hours or minutes."""
    kind = column_type(table, column).lower()
    if kind.startswith("timestamp"):
        return ref.copy()
    if kind.startswith("date"):
        return cast(ref, "TIMESTAMP")
    # Written as text: 2026-07-01 12:30:00, 20260701123000 or 20260701.
    return fragment(
        "coalesce(try(CAST(CAST(:r AS VARCHAR) AS TIMESTAMP)), "
        "try(date_parse(CAST(:r AS VARCHAR), '%Y%m%d%H%i%s')), "
        "try(date_parse(CAST(:r AS VARCHAR), '%Y%m%d')))",
        r=ref,
    )


def bucket(grain: str, day: exp.Expression) -> exp.Expression:
    """The day, week, month or year a DATE falls in."""
    return fragment("date_trunc(:g, :d)", g=string(grain), d=day)


def grain_of(table: TableKnowledge, ref: exp.Expression, column: str, grain: str) -> exp.Expression:
    """The period a row falls in, as a DATE whatever the column is written as: a bucket of
    a TIMESTAMP and one of a DATE are then the same value, as two tables' figures meet on
    it."""
    return bucket(grain, as_day(table, column, ref))


def grain_start(day: date, grain: str, after: int) -> date:
    """The first day of the period `after` grains past (before, when negative) the one
    `day` is in."""
    if grain == "year":
        return date(day.year + after, 1, 1)
    if grain == "day":
        return day + timedelta(days=after)
    if grain == "week":
        monday = day - timedelta(days=day.weekday())
        return monday + timedelta(days=7 * after)
    index = day.year * 12 + day.month - 1 + after
    return date(index // 12, index % 12 + 1, 1)


def month_end(day: date) -> date:
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def months_later(day: date, months: int) -> date:
    """The same day `months` later (earlier when negative), kept within its month; a
    month's last day stays the last."""
    index = day.year * 12 + day.month - 1 + months
    first = date(index // 12, index % 12 + 1, 1)
    last = month_end(first)
    return last if day == month_end(day) else first.replace(day=min(day.day, last.day))


def shifted(period: Period, shift: str) -> Period:
    """The period before the question's: a year before; for a period from a month's
    first day, the same days of the months before it (a month so far against the same
    days of the last, a whole month against the whole last); otherwise as many days just
    before."""
    start, end = period.start, period.end
    if shift == "year_ago":
        return Period(start=months_later(start, -12), end=months_later(end, -12))
    if start.day == 1:
        months = (end.year - start.year) * 12 + end.month - start.month + 1
        return Period(start=months_later(start, -months), end=months_later(end, -months))
    return Period(start=start - (end - start) - timedelta(days=1), end=start - timedelta(days=1))
