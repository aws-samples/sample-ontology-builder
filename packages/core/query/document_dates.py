"""What the words say of the parts of dates a calculation keeps rows by (core.query.written_parts).

"Calls from ten at night until six" is kept by `HOUR(x) >= 22 OR HOUR(x) < 6`, "the stock of the
1st and the 11th" by `DAY(x) IN (1, 11)`, "at weekends" by `DAY_OF_WEEK(x) >= 6`. The number SQL
writes is not always the one the words do: an hour is told by either clock, a time to its minute
or by its hour alone, and a day of the week, a month or the last day of one by its name. So each
value is looked for as the part it is of (`unsaid`), and one the words write in no digits is said
by those the reading quotes for it in `codes`, as the words that mean a code are. One said by
neither is told back: a month's last day taken for "the stock of a month" is a guess, however
usual, and what a week leaves out is the words' to say.

A value the words do say may still stand for another than they mean, and no code can tell: "until
six" ends at six where `HOUR(x) <= 6` keeps 06:59, "ten at night" is no hour 10, and Saturday is
no day 7. A reading is shown what such a value is, once (`in_doubt`).
"""

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import NamedTuple

from pydantic import BaseModel

from core.knowledge.date_parts import PARTS, DatePart
from core.query.plan.held import _walk
from core.query.spec import ColumnsCompared, Condition


@dataclass(frozen=True)
class OfDate:
    """A column a reading names for a part of a date: the date's own, by its table and as SQL
    writes it (`name`), and which part (`kind`, of core.knowledge.date_parts)."""

    table: str
    column: str
    kind: str
    name: str

    @property
    def part(self) -> DatePart:
        return PARTS[self.kind]

    @property
    def said(self) -> str:
        """The part as the model is told of it: "calls.rung_at (hour, 0 to 23)"."""
        return self.part.said["en"].format(of=self.name)


type Dates = Mapping[tuple[str, str], OfDate]


class Kept(NamedTuple):
    """A value a condition holds a part of a date to, and how."""

    of: OfDate
    op: str
    value: str

    @property
    def place(self) -> tuple[str, str, str]:
        """What words are quoted for: the date's own column, and the value."""
        return self.of.table, self.of.column, self.value


@dataclass(frozen=True)
class Said:
    """What words say, as a value is looked for among it: the numbers they write in digits, those
    told of their letters, the times of day they write to the minute, the days (and the first of
    each month they write with its year), and those quoted for a value, by the date's own column
    and the value."""

    numbers: Set[Decimal]
    letters: Set[Decimal]
    clock: Set[tuple[int, int]]
    days: Set[date]
    quoted: Mapping[tuple[str, str, str], str]


# A time of day to its minute: with its colon, or each number with a mark of its own after it.
_BEGINS = r"(?<![\d.,:\uff1a])(\d{1,2})\s?"
_COLON = re.compile(rf"{_BEGINS}[:\uff1a]\s?([0-5]\d)(?!\d)(?:[:\uff1a][0-5]\d(?!\d))?")
_MARKED = re.compile(rf"{_BEGINS}[^\W\d_]\s?([0-5]?\d)\s?[^\W\d_]")


def times_written(words: str) -> tuple[set[tuple[int, int]], str]:
    """The times of day `words` write to the minute, and `words` without those of a colon, whose
    minutes are no hour and no day of their own."""
    found = [*_COLON.finditer(words), *_MARKED.finditer(words)]
    return {(int(m[1]), int(m[2])) for m in found}, _COLON.sub(" ", words)


def kept_by(parts: Iterable[BaseModel], dates: Dates) -> list[Kept]:
    """Each value a calculation holds a part of a date to."""
    return [k for c in _conditions(parts) for k in _values_of(c, dates)]


def unsaid(kept: Sequence[Kept], said: Said) -> list[Kept]:
    """Those the words do not say."""
    return [k for k in dict.fromkeys(kept) if _said_by(k, said) is None]


def numbers_used(kept: Sequence[Kept], said: Said) -> set[Decimal]:
    """The numbers of the words that say them: the 10 of "10 p.m." is the hour 22."""
    return {n for k in kept for n in _said_by(k, said) or ()}


def days_of(kept: Sequence[Kept]) -> set[date]:
    """The days the months and the years that rows are kept by begin and end at."""
    dated = [k for k in kept if k.of.kind in ("year_month", "year")]
    return {day for k in dated for day in _its_first_days(k.of.part, k.value)}


def in_doubt(kept: Sequence[Kept], said: Said) -> str:
    """What those of the values the words say are, whose number may be another's: as a reading is
    asked of them. "" where there is none.

    An hour alone is kept to its last minute: `HOUR(x) <= 6` keeps 06:59, where the words may end
    at six, and `HOUR(x) > 22` leaves 22:30 out. Not so one they write with that minute, or as the
    hour after it alone ("before 7"). Which half of the day "10 at night" is of no list here says:
    where every hour is one that both halves have, each is told with its own. And which day of the
    week a number is, SQL alone says."""
    kept = [k for k in dict.fromkeys(kept) if _said_by(k, said) is not None]
    of_time = [int(k.value.partition(":")[0]) for k in kept if k.of.part.of_time]
    of_both_halves = all(1 <= hour <= 12 for hour in of_time)
    each: dict[OfDate, dict[str, None]] = {}
    for k in kept:
        so = [*_its_end(k, said), *_its_day(k, said)]
        if k.of.part.of_time and of_both_halves:
            so.append(_its_half(k.value))
        if so:
            each.setdefault(k.of, {}).update(dict.fromkeys(so))
    return "; ".join(f"{of.said}: {', '.join(so)}" for of, so in each.items())


def told(lacking: Sequence[Kept]) -> str:
    """What the model is told of the values no words say."""
    each: dict[OfDate, list[str]] = {}
    for of, _, value in lacking:
        each.setdefault(of, []).append(value)
    named = "; ".join(f"{of.said}: {', '.join(dict.fromkeys(v))}" for of, v in each.items())
    days = dict.fromkeys(f"{k.value} is {_WEEK[k.value]}" for k in lacking if of_a_week(k))
    if days:
        named = f"{named} ({', '.join(days)})"
    return (
        f"rows are kept by what the words do not write in digits: {named}. For each of these "
        "give in `codes` the words that mean it, copied exactly from the definition or a rule the "
        "calculation carries out: `table` and `column` are the date's, `value` is as it stands "
        "here. What no words mean is no part of the calculation: where they do not say which day "
        "or time is meant, ask it in `missing`"
    )


def of_a_week(k: Kept) -> bool:
    """Whether it is a day of the week, whose number SQL alone gives it."""
    return k.of.kind == "day_of_week"


def of_any_year(parts: Sequence[BaseModel], dates: Dates) -> list[str]:
    """The pairs of dates held against each other by their month, their quarter or their day of
    the month alone, and by nothing that says the year: May is May ten years on."""
    alone: dict[frozenset[tuple[str, str]], str] = {}
    with_years: set[frozenset[tuple[str, str]]] = set()
    for _, m in (x for p in parts for x in _walk(p)):
        if not isinstance(m, ColumnsCompared):
            continue
        one, other = (dates.get((c.table, c.column)) for c in (m.column, m.other))
        if one is None or other is None:
            continue
        pair = frozenset({(one.table, one.column), (other.table, other.column)})
        if one.kind in ("date", "year_month", "year"):
            with_years.add(pair)
        elif one.kind in ("quarter_of_year", "month_of_year", "day_of_month"):
            alone.setdefault(pair, f"{one.said} {m.op} {other.said}")
    return [said for pair, said in alone.items() if pair not in with_years]


def quoted_for(codes: Iterable[tuple[str, str, str]], dates: Dates) -> set[tuple[str, str, str]]:
    """Of what is quoted in `codes` (its table, its column as the reading wrote it, its value),
    the values of parts of dates, each by the date's own column."""
    return {
        (of.table, of.column, _plain(value))
        for table, column, value in codes
        for of in dates.values()
        if of.table == table and of.column.casefold() in re.findall(r"\w+", column.casefold())
    }


# ---- pieces ------------------------------------------------------------------------------

# Which day of the week each of SQL's numbers is, as a model is told of it.
_WEEK = dict(
    zip(
        "1234567",
        ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
        strict=True,
    )
)


def _its_end(k: Kept, said: Said) -> Iterator[str]:
    """Where the rows end, or begin, that an hour alone keeps up to its last minute, or after it:
    of an hour the words write, and not by that minute."""
    if k.of.kind != "hour_of_day" or k.op not in ("<=", ">"):
        return
    hour = int(k.value)
    if k.place not in said.quoted and _as_written(hour, None, said) is None:
        return
    if _as_written(hour, 59, said) is not None:
        return
    if k.op == "<=":
        yield f"<= {hour} is until {hour:02d}:59, not until {hour:02d}:00"
    else:
        yield f"> {hour} is from {hour + 1:02d}:00 on, not from {hour:02d}:00"


def _its_half(value: str) -> str:
    """Which half of the day a time of an hour that both halves have is of, and what the other's
    is."""
    written_so, of, minute = value.partition(":")
    hour = int(written_so)
    if hour == 12:
        return f"{value} is at noon, and at midnight it is {'00' if of else 0}{of}{minute}"
    return f"{value} is in the morning, and in the evening it is {hour + 12}{of}{minute}"


def _its_day(k: Kept, said: Said) -> Iterator[str]:
    """Which day of the week a number is, beside the words quoted for it."""
    if of_a_week(k):
        yield f"{k.value} is {_WEEK[k.value]} ({' '.join(said.quoted[k.place].split())!r})"


def _conditions(parts: Iterable[BaseModel]) -> Iterator[Condition]:
    return (m for p in parts for _, m in _walk(p) if isinstance(m, Condition))


def _values_of(c: Condition, dates: Dates) -> Iterator[Kept]:
    of = dates.get((c.table, c.column))
    if of is None or c.op in ("is null", "is not null"):
        return
    values = c.value if isinstance(c.value, list) else [c.value]
    ops = (">=", "<=") if c.op == "between" else [c.op] * len(values)
    yield from (Kept(of, op, _plain(v)) for op, v in zip(ops, values, strict=True))


def _plain(value: str) -> str:
    """A whole number as it is written plainly ("06" and "6.0" are 6); a text as it stands."""
    whole = re.fullmatch(r"\s*\+?0*(\d+)(?:\.0*)?\s*", value)
    return whole[1] if whole else value.strip()


def _said_by(k: Kept, said: Said) -> set[Decimal] | None:
    """The numbers of the words that say a value, none where they say it without one; None: they
    do not say it."""
    part, value = k.of.part, k.value
    if k.place in said.quoted:
        return set()
    if not (part.number or part.of_time):
        return set() if _a_day_said(k, said.days) else None
    if part.of_time:
        return _a_time_said(k, said)
    n = Decimal(value)
    if n in said.letters:
        return set()
    # Which number a day of the week has is SQL's own, and none is left of a month on its last.
    by_name = part.name == "day_of_week" or (part.name == "days_left_in_month" and not n)
    return {n} if n in said.numbers and not by_name else None


def _a_day_said(k: Kept, days: Set[date]) -> bool:
    """Whether the words write the day, or the month, that rows are kept from, to or on: "until
    the 31st of March" is before April as it is no later than March."""
    if k.of.kind == "date":
        first = date.fromisoformat(k.value)
        after = first + timedelta(days=1) if first < date.max else first
    else:
        first, after = _its_first_days(k.of.part, k.value)
    ends = {">=": first, "<": first, "<=": after, ">": after}.get(k.op, first)
    return first in days or (k.op in (">=", "<", "<=", ">") and _beside(ends) & days != set())


def _beside(day: date) -> set[date]:
    """A day a range begins with, and the one before it, which another range ends with."""
    return {day} if day == date.min else {day, day - timedelta(days=1)}


def _its_first_days(part: DatePart, value: str) -> tuple[date, date]:
    """The first day of a month or a year, and of the next one."""
    if part.name == "year":
        year = int(value)
        return date(year, 1, 1), date(min(year + 1, 9999), 1, 1)
    year, month = (int(x) for x in value.split("-"))
    after = (year + month // 12, month % 12 + 1)
    return date(year, month, 1), date(*after, 1) if after[0] <= 9999 else date(year, month, 1)


def _a_time_said(k: Kept, said: Said) -> set[Decimal] | None:
    written_so, _, minute = k.value.partition(":")
    hour, to_the_minute = int(written_so), int(minute) if minute else None
    if (k.op, k.value) in ((">=", "0"), (">=", "00:00"), ("<=", "23"), ("<=", "23:59")):
        return {Decimal(0), Decimal(12), Decimal(24)}  # any time there is, from midnight
    found = [_as_written(*x, said) for x in _ways(hour, to_the_minute, k.op)]
    told = [x for x in found if x is not None]
    return {n for x in told for n in x} if told else None


def _ways(hour: int, minute: int | None, op: str) -> Iterator[tuple[int, int | None]]:
    """The times that say where rows are kept from or to: the one itself, by its hour alone
    where it is on the hour, and the one a minute before it or after ("until 05:59" is before 6,
    and "before 6" is no later than the hour 5)."""
    yield hour, minute
    first = hour * 60 + (minute or 0)
    last = first + (59 if minute is None else 0)
    if op in ("<", ">="):
        beside = [first - 1, first]
    elif op in ("<=", ">"):
        beside = [last, last + 1]
    else:
        beside = [first] if minute == 0 else []
    for at in beside:
        of, its_minute = divmod(at % (24 * 60), 60)
        yield of, its_minute
        if its_minute == 0:
            yield of, None


def _as_written(hour: int, minute: int | None, said: Said) -> set[Decimal] | None:
    """The numbers by which the words write a time of day, by either clock (midnight is 24 and 12
    too, and noon 0 where the afternoon begins with it); None: they do not."""
    ways = {0: {0, 12, 24}, 12: {0, 12}}.get(hour, {hour, hour - 12} if hour > 12 else {hour})
    if minute is not None:
        of = {(h, m) for h, m in said.clock if h in ways and m == minute}
        return {Decimal(x) for both in of for x in both} if of else None
    digits = {n for h in ways if (n := Decimal(h)) in said.numbers}
    digits |= {Decimal(x) for h, m in said.clock if h in ways and m == 0 for x in (h, m)}
    return digits if digits or said.letters & set(map(Decimal, ways)) else None
