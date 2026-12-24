"""A day a query keeps rows by, counted from the day its question is asked by a length of time
someone said.

"An active customer logged in within the last 7 days" is written as the day 7 days back. That
day holds the 7 and writes none: read for its digits it says 2026, 12 and 16, so a right query
was sent back for leaving the 7 out, and its cut-off taken for one the writer made up
(2026-12-23: 39 of 40 recorded answers to such a definition, one in ten of them wrong after
it). What length a day holds is found on the calendar alone: whether it is that many hours,
days, weeks, months or years from the day asked, before it or after. The words around the number
are not read, so it is one rule in every language, and a number that counts something else is
held only by a day that happens to be as far.
"""

from collections.abc import Collection, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime

from core.query.spec import QuerySpec

# A writer counts the first day in or leaves it out ("within 7 days": from the day 7 days back,
# or from the one after it).
_SLACK = 1
# The longest length read, in its own unit (RelativePeriod.n's bound), and in months.
_LONGEST = 3660
_LONGEST_MONTHS = 1200

_asked_on: ContextVar[date | None] = ContextVar("counted_asked_on", default=None)


@contextmanager
def asked_on(day: date | None) -> Iterator[None]:
    """The day this question is asked on, as its writers are given it, while it is answered:
    what a length of time it is told of is counted from."""
    token = _asked_on.set(day)
    try:
        yield
    finally:
        _asked_on.reset(token)


def asked_day() -> date | None:
    """The day this question is asked on; None when no one said which it is."""
    return _asked_on.get()


def day_written(value: str) -> date | None:
    """The calendar day a condition's value writes (2026-09-24, 20260924, with a time
    after it or not); None for any other value."""
    text = value.strip()
    for size, shape in ((10, "%Y-%m-%d"), (8, "%Y%m%d")):
        head = text[:size]
        if len(head) == size and (len(text) == size or not text[size].isdigit()):
            try:
                return datetime.strptime(head, shape).date()
            except ValueError:
                continue
    return None


def _months_from(asked: date, months: int) -> tuple[date, date]:
    """The day `months` from `asked`: a month's last day counted to the last of its month, and
    to the same day of it."""
    from core.query.plan.periods import bucket_start, month_end, months_later, shifted_bucket

    first = shifted_bucket(bucket_start(asked, "month"), "month", months)
    return months_later(asked, months), first.replace(day=min(asked.day, month_end(first).day))


def counted(day: date, asked: date, n: float) -> bool:
    """Whether `day` is `n` hours, days, weeks, months or years from `asked`, before it or
    after."""
    if not float(n).is_integer() or not 1 <= n <= _LONGEST:
        return False
    whole, apart = int(n), abs((day - asked).days)
    spans = [whole, 7 * whole, *([whole // 24] if whole % 24 == 0 else [])]
    if any(abs(apart - span) <= _SLACK for span in spans):
        return True
    way = -1 if day < asked else 1
    return any(
        abs((there - day).days) <= _SLACK
        for months in (whole, 12 * whole)
        if months <= _LONGEST_MONTHS
        for there in _months_from(asked, way * months)
    )


def counted_by(n: float, days: Collection[date]) -> bool:
    """Whether one of `days` is `n` hours, days, weeks, months or years from the day this
    question is asked on; False when no one said which day that is."""
    asked = _asked_on.get()
    return asked is not None and any(counted(day, asked, n) for day in days)


def ends_now(op: str, day: date) -> bool:
    """Whether a bound of rows on `day` only ends them at the day asked: that day itself, or
    the one after it, left out. It keeps every row to now, and is no cut-off of a word's."""
    asked = _asked_on.get()
    if asked is None or op.casefold() not in ("<", "<=", "between"):
        return False
    return 0 <= (day - asked).days <= 1


def days_kept_by(spec: QuerySpec) -> frozenset[date]:
    """The days the conditions of a spec, at any depth, compare with: never its period's, which
    is the question's own."""
    from core.query.default_filter import _conditions

    written = (
        value
        for c in _conditions(spec)
        for value in (c.value if isinstance(c.value, list) else [c.value])
        if value
    )
    return frozenset(day for value in written if (day := day_written(str(value))) is not None)
