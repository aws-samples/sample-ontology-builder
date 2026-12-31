"""A question's period on the calendar (query-compiler.md).

A relative period is found against the reference day supplied by its caller. A week starts
on Monday. The last n days are the n whole days before that reference day.
A stated period's `quote` must be the question's own words and state a year: a month, a
day or a range of days said without one is a `named` or `named_range` relative period,
whose year the calendar decides.
"""

import re
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

from core.query.plan.errors import ResolveError
from core.query.spec import Period, RelativePeriod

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


# The fields a kind needs, and the fields it takes (no kind takes them all).
_FIELDS = ("n", "month", "day", "to_month", "to_day")
# A month's last week's year, as the question says it (a number, or so many years back).
_YEARS = ("year", "years_back")
_RANGE = ("month", "day", "to_month", "to_day")
_NEEDS = {
    "last_n_days": ("n",),
    "last_n_months": ("n",),
    "named": ("month",),
    "named_range": _RANGE,
    "month_last_week": ("month",),
}
_TAKES = {
    "last_n_days": {"n"},
    "last_n_months": {"n"},
    "named": {"month", "day"},
    "named_range": set(_RANGE),
    "month_last_week": {"month", "year", "years_back"},
}


def _fields_as_asked(period: RelativePeriod) -> None:
    needs = _NEEDS.get(period.relative, ())
    takes = _TAKES.get(period.relative, set())
    given = {f for f in (*_FIELDS, *_YEARS) if getattr(period, f) is not None}
    if any(getattr(period, f) is None for f in needs) or given - takes:
        raise ResolveError(
            "period.relative_fields",
            relative=period.relative,
            needs=", ".join(needs) or "없음",
            extra=", ".join(sorted((set(_FIELDS) | given) - takes)),
        )


def clock_from(period: RelativePeriod, today: date, question: str | None) -> date:
    """Definition table period.from_day: the day a relative period is found from, the stated day it
    is said from (the question's words naming it, with its year), else `today`. A period
    by name is found on no clock's days but its own: it takes none."""
    day = period.from_day
    if day is None:
        return today
    if period.relative in ("named", "named_range", "month_last_week"):
        raise ResolveError("period.from_day_named", relative=period.relative)
    if day.start != day.end:
        raise ResolveError("period.from_day_range", start=str(day.start), end=str(day.end))
    check_quote(day, question)
    return day.start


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
            # the day before today.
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
        case "named_range":
            assert period.month and period.day and period.to_month and period.to_day
            return _named_range((period.month, period.day), (period.to_month, period.to_day), t)
        case "month_last_week":
            assert period.month is not None
            return _month_last_week(period.month, t, period.year, period.years_back)
    raise AssertionError(period.relative)


def _month_last_week(
    month: int, clock: date, year: int | None, years_back: int | None
) -> tuple[date, date]:
    """The Monday-to-Sunday week holding the month's last day (the one week every project
    counts): of the year stated, of the year so many before today's, else of the latest
    year that week has begun by today ("12월 마지막 주" asked in October is last year's)."""
    if year is None:
        year = clock.year - (years_back or 0)
        while years_back is None and _last_week_start(year, month) > clock:
            year -= 1
    start = _last_week_start(year, month)
    return start, start + timedelta(days=6)


def _last_week_start(year: int, month: int) -> date:
    """The Monday of the week holding the month's last day."""
    return monday(month_end(_month_start(year, month)))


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


def _named_range(first: tuple[int, int], last: tuple[int, int], clock: date) -> tuple[date, date]:
    """The latest (month, day)..(month, day) begun on or before today, as named(month) is:
    its end today while it runs. A last day before the first in the year ends in the next
    year ("12월 20일~1월 5일")."""
    for year in range(clock.year, clock.year - _YEARS_BACK, -1):
        try:
            start = date(year, *first)
            end = date(year + (last < first), *last)
        except ValueError:
            continue
        if start <= clock:
            return start, min(end, clock)
    raise ResolveError(
        "period.no_such_range", start=f"{first[0]}/{first[1]}", end=f"{last[0]}/{last[1]}"
    )


def _numbers(text: str) -> list[str]:
    return re.findall(r"\d+", text)


def states_year(period: Period) -> bool:
    """Whether a stated period's words name its year: its quote writes the year of its first
    or its last day in four digits (2026년 7월, 2026-07, FY2013), or the words of it the writer
    says name the year (Period.year_said, in the quote) write its last two digits ('26, 26년).
    Read off the period's own days, never a word for a year (올해, 작년: a relative period's).
    A period without a quote names none."""
    quote = period.quote
    if quote is None:
        return False
    years = {period.start.year, period.end.year}
    if any(len(n) == 4 and int(n) in years for n in _numbers(quote)):
        return True
    said = period.year_said
    if not said or _unspaced(said) not in _unspaced(quote):
        return False
    return any(len(n) == 2 and int(n) in {y % 100 for y in years} for n in _numbers(said))


def _unspaced(text: str) -> str:
    return re.sub(r"\s+", "", text)


def said_in(quote: str, question: str | None) -> bool:
    """Whether `quote` is the question's own words, its spacing aside, or the person's when
    an agent asks in its own words (service_choice.person_words): a date the person said
    that the agent's rewording left out is the question's too."""
    from core.query.service_choice import person_words

    said = [w for w in (question, person_words()) if w is not None]
    return not said or any(_unspaced(quote) in _unspaced(w) for w in said)


def check_quote(period: Period, question: str | None) -> None:
    """A stated period is the question's own words (a substring of it, its spacing aside:
    "2026-06-10~2026-06-21" quotes "2026-06-10 ~ 2026-06-21"), or the person's when it was
    asked back of them (told_parts.told_here), naming its year (states_year).
    Without a quote (a spec stored before quotes were asked) nothing is checked here."""
    from core.query.told_parts import told_here

    quote = period.quote
    if quote is None:
        return
    if not any(said_in(quote, words) for words in (question, *told_here())):
        raise ResolveError("period.quote_not_asked", quote=quote)
    if not states_year(period):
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
    """Definition table shift.period: a year before; a period from a month's first day, as many
    months before; any other, as many days just before. And what a period opens with, the
    question's or one of those: the one day before its first."""
    if shift.endswith("opening"):
        before = shift.removesuffix("opening").removesuffix("_")
        first = shifted_period(start, end, before)[0] if before else start
        return first - timedelta(days=1), first - timedelta(days=1)
    if shift == "year_ago":
        return months_later(start, -12), months_later(end, -12)
    if start.day == 1:
        months = (end.year - start.year) * 12 + end.month - start.month + 1
        return months_later(start, -months), months_later(end, -months)
    return start - (end - start) - timedelta(days=1), start - timedelta(days=1)


# ======================================================================================
# The days a condition on a date keeps, and the buckets none of them is in
# ======================================================================================

# Days as intervals, both ends included, in order and apart; date.min and date.max stand
# for no bound.
Days = tuple[tuple[date, date], ...]

EVERY_DAY: Days = ((date.min, date.max),)

_ONE = timedelta(days=1)


def _apart(days: Days) -> Days:
    """The days `days` leaves out, from date.min to date.max."""
    out: list[tuple[date, date]] = []
    start: date | None = date.min
    for first, last in days:
        if start is not None and first > start:
            out.append((start, first - _ONE))
        start = last + _ONE if last < date.max else None
    if start is not None:
        out.append((start, date.max))
    return tuple(out)


def days_kept(op: str, days: Sequence[date]) -> Days | None:
    """The days a row condition `op` of `days` keeps on a date column; None: a condition
    that keeps no set of days (like). A row of no date is no day: it is no bucket."""
    one = sorted(set(days))
    if op in ("=", "in"):
        return tuple((d, d) for d in one)
    if op in ("!=", "not in"):
        return _apart(tuple((d, d) for d in one))
    if op == "is null":
        return ()
    if op == "is not null":
        return EVERY_DAY
    if op == "between" and len(days) == 2:
        return ((days[0], days[1]),) if days[0] <= days[1] else ()
    if len(days) != 1:
        return None
    d = days[0]
    if op == "<":
        return ((date.min, d - _ONE),) if d > date.min else ()
    if op == "<=":
        return ((date.min, d),)
    if op == ">":
        return ((d + _ONE, date.max),) if d < date.max else ()
    if op == ">=":
        return ((d, date.max),)
    return None


def meet_days(a: Days, b: Days) -> Days:
    """The days both keep."""
    out = []
    for first, last in a:
        for other_first, other_last in b:
            start, end = max(first, other_first), min(last, other_last)
            if start <= end:
                out.append((start, end))
    return tuple(sorted(out))


def join_days(a: Days, b: Days) -> Days:
    """The days either keeps (the complement of those both leave out)."""
    return _apart(meet_days(_apart(a), _apart(b)))


def apart_days(days: Days) -> Days:
    """The days `days` leaves out."""
    return _apart(days)


def buckets_off(
    kept: Days, grain: str, start: date | None, end: date | None
) -> tuple[tuple[date, date], ...]:
    """The runs of a calendar's buckets (each run its first and last bucket) holding no
    day of `kept`: from bucket `start` to bucket `end` (TimeSpine: both or neither); a
    calendar of the rows' own buckets (no ends), those between two days kept (no row is
    before the first or after the last)."""
    if start is None:
        gaps = [(a[1] + _ONE, b[0] - _ONE) for a, b in pairwise(kept)]
    else:
        assert end is not None
        low, high = start, bucket_last(end, grain)
        gaps = [(max(a, low), min(b, high)) for a, b in _apart(kept)]
    runs = [_whole_buckets(a, b, grain) for a, b in gaps if a <= b]
    return tuple(r for r in runs if r is not None)


def buckets_in(first: date, last: date, grain: str) -> int:
    """How many buckets a run of them holds, from the one starting on `first` to the one
    starting on `last`."""
    if grain in ("day", "week"):
        return (last - first).days // (7 if grain == "week" else 1) + 1
    months = (last.year - first.year) * 12 + last.month - first.month
    return (months if grain == "month" else months // 12) + 1


def bucket_last(start: date, grain: str) -> date:
    """The last day of the bucket starting on `start` (the calendar's last: date.max)."""
    try:
        return shifted_bucket(start, grain, 1) - _ONE
    except OverflowError, ValueError:
        return date.max


def _whole_buckets(a: date, b: date, grain: str) -> tuple[date, date] | None:
    """The first and the last bucket wholly within days a to b; None: none is (one
    begun before `a` in the calendar's last bucket, or past its first)."""
    try:
        first = bucket_start(a, grain)
        if first < a:
            first = shifted_bucket(first, grain, 1)
        last = bucket_start(b, grain)
        if bucket_last(last, grain) > b:
            last = shifted_bucket(last, grain, -1)
    except OverflowError, ValueError:
        return None
    return (first, last) if first <= last else None
