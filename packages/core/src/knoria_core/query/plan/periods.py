"""A question's period on the calendar (COMPILER-DESIGN.md §2.1).

A relative period is found on the calendar, today in LOCAL_ZONE, whatever day the data
reaches (one clock for every project, the user's decision of 2026-09-27). A week starts
on Monday; the last n days are the n whole days before today.
A stated period's `quote` must be the question's own words and state a year: a month or
a day said without one is a `named` relative period, whose year the calendar decides.
"""

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from knoria_core.query.plan.errors import ResolveError
from knoria_core.query.spec import RelativePeriod

LOCAL_ZONE = ZoneInfo("Asia/Seoul")

# How many years back a named day is looked for (a 29 February: the leap year before).
_YEARS_BACK = 8


def today() -> date:
    return datetime.now(LOCAL_ZONE).date()


def month_end(day: date) -> date:
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _month_start(year: int, month: int) -> date:
    return date(year, month, 1)


def _previous_month(day: date) -> date:
    return (day.replace(day=1) - timedelta(days=1)).replace(day=1)


# The one field a kind needs, and the fields it takes (no kind takes all three).
_NEEDS = {"last_n_days": "n", "last_n_months": "n", "named": "month"}
_TAKES = {"last_n_days": {"n"}, "last_n_months": {"n"}, "named": {"month", "day"}}


def _fields_as_asked(period: RelativePeriod) -> None:
    needs = _NEEDS.get(period.relative)
    takes = _TAKES.get(period.relative, set())
    given = {f for f in ("n", "month", "day") if getattr(period, f) is not None}
    if (needs is not None and getattr(period, needs) is None) or given - takes:
        raise ResolveError(
            "period.relative_fields",
            relative=period.relative,
            needs=needs or "없음",
            extra=", ".join(sorted({"n", "month", "day"} - takes)),
        )


def relative_days(period: RelativePeriod, clock: date) -> tuple[date, date]:
    """The first and the last day (both included) of `period` with today = `clock`: the
    definition table of §2.1, row by row."""
    _fields_as_asked(period)
    t = clock
    match period.relative:
        case "today":
            return t, t
        case "yesterday":
            return t - timedelta(days=1), t - timedelta(days=1)
        case "this_week":
            return monday(t), t
        case "last_week":
            start = monday(t) - timedelta(days=7)
            return start, start + timedelta(days=6)
        case "this_month":
            return t.replace(day=1), t
        case "last_month":
            start = _previous_month(t)
            return start, month_end(start)
        case "this_year":
            return date(t.year, 1, 1), t
        case "last_year":
            return date(t.year - 1, 1, 1), date(t.year - 1, 12, 31)
        case "last_n_days":
            assert period.n is not None
            return t - timedelta(days=period.n), t - timedelta(days=1)
        case "last_n_months":
            # From today shifted back n months (its day clamped to that month's last) to
            # the day before today (decided 2026-10-02).
            assert period.n is not None
            back = t.month - 1 - period.n
            year, month = t.year + back // 12, back % 12 + 1
            start = _month_start(year, month)
            return start.replace(day=min(t.day, month_end(start).day)), t - timedelta(days=1)
        case "named":
            assert period.month is not None
            if period.day is None:
                year = t.year if period.month <= t.month else t.year - 1
                start = _month_start(year, period.month)
                return start, min(month_end(start), t)
            return (named_day := _named_day(period.month, period.day, t)), named_day
    raise AssertionError(period.relative)


def _named_day(month: int, day: int, clock: date) -> date:
    """The latest (month, day) on or before today."""
    for year in range(clock.year, clock.year - _YEARS_BACK, -1):
        try:
            found = date(year, month, day)
        except ValueError:
            continue
        if found <= clock:
            return found
    raise ResolveError("period.no_such_day", month=month, day=day)


# A year in a date as people write it: 2026년, 2026-07, 2026.7, 2026/07, '26, 26년, and the
# words that name one (올해, 작년 ...).
_YEAR = re.compile(
    r"(?<!\d)(19|20)\d{2}(?!\d)|'\d{2}(?!\d)|(?<!\d)\d{2}\s*년|올해|금년|작년|지난\s*해|전년|"
    r"재작년|내년|this year|last year|\b(19|20)\d{2}\b",
    re.IGNORECASE,
)


def states_year(quote: str) -> bool:
    """Whether a date as the question says it names its year."""
    return bool(_YEAR.search(quote))


def check_quote(quote: str | None, question: str | None) -> None:
    """A stated period is the question's own words (a substring of it) naming a year.
    Without a quote (the model is not asked for one yet) nothing is checked."""
    if quote is None:
        return
    if question is not None and quote not in question:
        raise ResolveError("period.quote_not_asked", quote=quote)
    if not states_year(quote):
        raise ResolveError("period.quote_without_year", quote=quote)


# ======================================================================================
# Buckets of a calendar (a time grain's periods, each named by its first day)
# ======================================================================================


def bucket_start(day: date, grain: str) -> date:
    """The first day of the bucket `day` is in: itself, its Monday, its month's or its
    year's first day."""
    if grain == "day":
        return day
    if grain == "week":
        return monday(day)
    if grain == "month":
        return day.replace(day=1)
    return day.replace(month=1, day=1)


def shifted_bucket(start: date, grain: str, n: int) -> date:
    """The bucket `n` buckets after the one starting on `start` (before it when n < 0)."""
    if grain == "day":
        return start + timedelta(days=n)
    if grain == "week":
        return start + timedelta(weeks=n)
    if grain == "month":
        months = start.year * 12 + start.month - 1 + n
        return date(months // 12, months % 12 + 1, 1)
    return date(start.year + n, 1, 1)


def months_later(day: date, months: int) -> date:
    """The same day `months` later (earlier when negative); a month's last day is the
    last day of the month it lands in."""
    first = shifted_bucket(bucket_start(day, "month"), "month", months)
    last = month_end(first)
    if day == month_end(day):
        return last
    return first.replace(day=min(day.day, last.day))


def shifted_period(start: date, end: date, shift: str) -> tuple[date, date]:
    """정의 표 shift.period: a year before; a period from a month's first day, as many
    months before; any other, as many days just before."""
    if shift == "year_ago":
        return months_later(start, -12), months_later(end, -12)
    if start.day == 1:
        months = (end.year - start.year) * 12 + end.month - start.month + 1
        return months_later(start, -months), months_later(end, -months)
    return start - (end - start) - timedelta(days=1), start - timedelta(days=1)
