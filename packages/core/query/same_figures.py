"""Whether two calculations compute one thing, told by computing both on rows made up here:
no model, no database. Two readings of a definition are written in different ways ("Σx / n"
and an average, a limit put on x or on x / 10, a sum's sides either way round); compared by
how they are written, most would differ, and compared by nothing, a reading that put a
weight on the wrong column would pass.

The rows (`_Rows`) hold, for each column either calculation reads, the values that tell its
readings apart: on both sides of every number it is compared with, each value a condition or
a mapping names and one none does, text on each side of what a pattern says, and numbers spread
over sizes; some the same in two columns compared with each other. A number computed of them is,
on some rows, just what it is held against, a little under it and a little over it (x / 100 over
0.8 is not x / 100 over 0.85). The times of a row are near one another: about each day a
calculation names, as far apart as it holds two of them to be, and a second more or less. They
are told to the second, so 24 hours counted whole, which are up to an hour more, are told from
24 hours by the clock; a second counted whole is a second. A part of a date (`Dates.parts`: its
hour, the day of the week) is what the date a row holds has of it, and a row where it is to be
another is one whose date is moved there.
Rows taken so by chance are kept by hardly any of many conditions together, and two calculations
that part in one of those would be one. So for each group of conditions (those of a figure's
rows, the parts of an either-or, what a class is of) a row is brought to where any one of them
alone decides, and beside it stand those with one column changed to each value that tells its
readings apart, the others following that are held against it (`_Rows._decided`). Of a number
made of parts, each with conditions of its own, that is where the rest of them come just to one
side of what it is held against or the other.
A row holds a value in every column but one a calculation asks of whether it holds any: what a
figure is where a value is missing the words seldom say, and where neither does it is not
decided here; where one does, some rows hold none (a rule that a stay of no head count is left
out: 2026-12-24). A figure made of a number of each thing by itself is computed over things that
have few of the rows and many (`_Things`): the average of their averages is not that of all the
rows. A calculation that uses what is not computed here (Uncomputed) is the same only as one
written the same (core.query.plan.held.canonical).

Whether a calculation keeps its digits is told on such rows too (`digits_lost`).
"""

import math
import random
import re
from calendar import monthrange
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from fractions import Fraction
from functools import cache
from itertools import pairwise
from typing import Any, Protocol, Self

from core.knowledge.date_parts import PARTS, DatePart, part_of
from core.knowledge.days import day_of
from core.knowledge.model import KnowledgeSnapshot
from core.query.plan.expression import as_written, brought_to, exact, function_of
from core.query.plan.held import _rewritten, _walk, canonical
from core.query.spec import (
    COUNTED_BY_DATE,
    SPREADS,
    Between,
    Case,
    CaseBranch,
    ColumnRef,
    ColumnsCompared,
    Condition,
    ConditionTree,
    DatePoint,
    Derived,
    ElapsedTime,
    Expression,
    FigureFormula,
    Labels,
    Mapped,
    Measure,
    Moment,
    NumbersCompared,
)
from core.query.written_sql import told_as

# A column: its table and its name.
Key = tuple[str, str]
Value = float | str | None
Row = dict[Key, Value]

# How many sets of rows two calculations are computed on, and the rows of a table in one:
# a different number for each table, so a count of one is never a count of another.
_SETS = 6
_ROWS = 40
# The rows more for each length of time two times are held apart by: a few just that long.
_FOR_EACH = 12
# The rows made at each number a computed one is held against, how far from it those beside it
# are, and the numbers a column is tried with to find where it is passed.
_AT_EACH = 4
_BESIDE = 1e-6
_TRIED = tuple(sign * 10.0**n for sign in (1, -1) for n in range(-3, 13))
# How often the columns that keep a row from where one condition alone decides are gone over to
# bring it there, the most columns of a condition that are brought after one of them, and how
# many times a row beside it may be there where rows are counted.
_PASSES = 2
_FEW = 3
_TIMES = 3
# How many sets of such rows there are where each row tells by itself, and none are counted.
_DECIDED = 2
# How far from the times a row holds one is tried, in days, to find where it is passed.
_DAYS_TRIED = (0, 1, 30, 400, 40_000)
# The things the rows of a table are of where a figure is made of a number of each, by how many
# of so many rows each has.
_OF_EACH = (1, 1, 2, 3, 5, 8, 13)
# Sizes a number is taken from, beside those around the numbers it is compared with.
_SIZES = (0.05, 0.4, 0.9, 1.3, 2.5, 7.0, 11.0, 26.0, 70.0, 130.0, 480.0, 1900.0, 26000.0)
_NONE_NAMED = "\x00none of those named"
# Of a column asked of whether it holds a value, the share of rows that hold none.
_MISSING = 0.2
# What keeps the rows of the values it names, or all others, whatever their order.
_NAMING = frozenset({"=", "!=", "in", "not in"})
# The seconds of each unit a length of time is told in.
_DAY = 86_400
_SECONDS = {"second": 1, "minute": 60, "hour": 3_600, "day": _DAY}
# With them the longest a month and a year can be: by then one is over.
_LONGEST = {**_SECONDS, "month": 31 * _DAY, "year": 366 * _DAY}
# Of two times a calculation holds no number against, how far apart they may be: two days, and
# where months or years are counted, some of those too, or none is over in any row.
_APART = 2 * _DAY
_SOME = 5
# The day a question is asked of, on the line of all days: past any a document names. It is one
# for every second set of rows and another for those between, or the first day of its quarter and
# of its year, counted to by the calendar, would be one day in all of them.
_TODAY = date(2222, 2, 2)
_ASKED_ON = (_TODAY, date(2222, 6, 12))
# Where each row has the one of its set, as the number of the day.
_ASKED: Key = ("", "\x00asked")
# The share of rows whose date is moved to where a part of it is what tells its readings apart,
# and how far apart two dates of a row may be for a part of the one to be another of the other.
_PART_TOLD = 0.7
_PARTS_APART = {
    "date": (_DAY,),
    "year_month": (31 * _DAY, 366 * _DAY),
    "year": (366 * _DAY,),
    "quarter_of_year": (92 * _DAY, 366 * _DAY),
    "month_of_year": (31 * _DAY, 366 * _DAY),
    "day_of_month": (_DAY, 31 * _DAY),
    "days_left_in_month": (_DAY, 31 * _DAY),
    "day_of_week": (_DAY, 7 * _DAY),
    "hour_of_day": (3_600, _DAY),
    "time_of_day": (60, _DAY),
}
# How long it is until a part of a date is the same again: in months, and in days.
_PARTS_AGAIN = {
    "quarter_of_year": (12, 0),
    "month_of_year": (12, 0),
    "day_of_month": (1, 0),
    "days_left_in_month": (1, 0),
    "day_of_week": (0, 7),
    "hour_of_day": (0, 1),
    "time_of_day": (0, 1),
}
# A number whose values lie near one another and far from 0 (`digits_lost`): its column here,
# where they are, and how far from there.
_CLOSE = "\x00close"
_FAR, _NEAR = 1_000_000.0, 0.01
# What the last digit of a double is of it; and how much of a step may be off before it is lost.
_LAST_DIGIT = Fraction(1, 2**52)
_GONE = Fraction(1, 1000)


class _Time(int):
    """A time a row holds, as the seconds to it."""


class _Day(_Time):
    """One whose column holds days alone: the seconds to its start."""


class Uncomputed(Exception):
    """A part these rows do not compute (a percentile, a set of codes, a figure of groups)."""


class Dates(frozenset[Key]):
    """The columns that hold days alone, of the times two calculations read; and, of the names
    they read, those that are a part of a date (core.knowledge.date_parts), each with the date's
    own column and which part it is."""

    parts: Mapping[Key, tuple[str, DatePart]]

    def __new__(
        cls,
        days: Iterable[Key] = (),
        parts: Mapping[Key, tuple[str, DatePart]] | None = None,
    ) -> Self:
        made = super().__new__(cls, days)
        made.parts = parts or {}
        return made


def dates_of(view: KnowledgeSnapshot, *read: Any) -> Dates:
    """The dates of what is read, for it to be computed on rows (`days`, below)."""
    named = {
        (m.table or "", m.column)
        for x in read
        for _, m in _walk(x)
        if isinstance(m, Condition | ColumnRef | DatePoint | Mapped | Measure) and m.column
    }
    days: set[Key] = set()
    parts: dict[Key, tuple[str, DatePart]] = {}
    for table in view.tables:
        for name in (name for of, name in named if of == table.id):
            if (found := part_of(table, name)) is not None:
                parts[table.id, name] = (found[0].name, found[1])
            own = name if found is None else found[0].name
            held = any(c.name == own for c in table.columns)
            if held and told_as(view, table.id, own) == "day":
                days.add((table.id, own))
    return Dates(days, parts)


# (`days`, below: the columns that hold days alone, of the times the two read; `dates_of`, where a
# part of one may be read.)


def figures_alike(a: Expression, b: Expression, days: Set[Key] = frozenset()) -> bool:
    """Two numbers of a row are one on every row."""
    return _alike(a, b, _number, days)


def times_of(a: Expression, b: Expression, days: Set[Key] = frozenset()) -> Decimal | None:
    """How many times `b` the number of a row `a` is, where that is one power of ten on every
    row (a percentage is 100 of the share it is of); None of any other two, and of two that
    are one."""
    try:
        every = (row for rows in _sets([a, b], days) for row in rows.of(""))
        told = [(_number(a, row), _number(b, row)) for row in every]
    except Uncomputed:
        return None
    if any((one is None) != (other is None) or bool(one) != bool(other) for one, other in told):
        return None
    times = [one / other for one, other in told if one and other]
    if not times or times[0] <= 0 or any(not _near(x, times[0]) for x in times):
        return None
    by = round(math.log10(times[0]))
    return Decimal(10) ** by if by and _near(times[0], 10.0**by) else None


def conditions_alike(
    a: Condition | ConditionTree, b: Condition | ConditionTree, days: Set[Key] = frozenset()
) -> bool:
    """Two conditions keep the same rows."""
    return _alike(a, b, _holds, days)


def conditions_apart(
    a: Condition | ConditionTree, b: Condition | ConditionTree, days: Set[Key] = frozenset()
) -> bool:
    """Two conditions keep other rows, told on rows: not where these compute no part of one."""
    return _on_rows(a, b, _holds, days) is False


def met_by_some(c: Condition | ConditionTree, days: Set[Key] = frozenset()) -> bool | None:
    """Whether a row may meet a condition, told on rows: None where these compute no part of it."""
    try:
        return any(_holds(c, row) for rows in _sets([c], days) for row in rows.of(""))
    except Uncomputed:
        return None


def measures_alike(
    a: Sequence[Measure],
    b: Sequence[Measure],
    days: Set[Key] = frozenset(),
    of_each: tuple[Sequence[Measure], Sequence[Measure]] = ((), ()),
) -> bool:
    """The last of each, a figure of many rows, is one figure. `of_each`: of figures of the
    numbers of each thing, what those are, the last of them the number read (the table "over",
    each by its place the column "m0", "m1"). By which thing the rows are gathered is not told
    here (core.query.document_things.one_thing)."""
    try:
        return all(_near(one, other) for one, other in _figures(a, b, days, of_each))
    except Uncomputed:
        return [[_shape(m) for m in x] for x in (a, of_each[0])] == [
            [_shape(m) for m in x] for x in (b, of_each[1])
        ]


def measures_apart(
    a: Sequence[Measure], b: Sequence[Measure], days: Set[Key] = frozenset()
) -> bool:
    """The last of each is another figure, told on rows: not where these compute no part of one,
    nor where one is the other in another unit (0.93, and 93 for a percent of it)."""
    times: float | None = None
    try:
        for one, other in _figures(a, b, days):
            if not one and not other:
                continue
            if not one or not other or not _near(one / other, times or one / other):
                return True
            times = one / other
    except Uncomputed:
        return False
    return False


def _figures(
    a: Sequence[Measure],
    b: Sequence[Measure],
    days: Set[Key],
    of_each: tuple[Sequence[Measure], Sequence[Measure]] = ((), ()),
) -> Iterator[tuple[float | None, float | None]]:
    """What the last of each comes to, on each set of rows."""
    for rows in _sets([*(of_each[0] or a), *(of_each[1] or b)], days):
        one, other = (
            _figure(made, len(made) - 1, _Things(rows, of, rows.seed) if of else rows)
            for made, of in zip((a, b), of_each, strict=True)
        )
        yield one, other


def digits_lost(measures: Sequence[Measure]) -> bool:
    """Whether a figure takes a total of many rows from one so near it that what is left is how
    the two were rounded, where the values of one number lie near one another and far from 0. The
    average of their squares less the square of their average is how far apart they lie: of a
    million and a few hundredths the two are one number to the last digit a double holds. One
    total less another, a share or a growth keep their digits there. Each number that is added up
    is taken so in turn, the others of every size."""
    if all(m.derive is None for m in measures):
        return False
    read = [_on_each_row(m) for m in measures]
    summed: list[tuple[str, Expression]] = []
    for m in read:
        if m.aggregation in ("sum", "avg") and m.expression is not None:
            for x in (m.expression, *_read_of_a_row(m.expression)):
                summed += [(m.table or "", x)] if (m.table or "", x) not in summed else []
    try:
        return any(_a_step_lost(_close(read, table, number)) for table, number in summed)
    except Uncomputed:
        return False


def _on_each_row(m: Measure) -> Measure:
    """`m` with what it adds up, or picks from, as a number computed on each row, though it is a
    column's or the time between two dates."""
    if m.aggregation in (None, "count", "count_distinct", "first", "last"):
        return m
    if m.column is not None:
        number = Expression(column=ColumnRef(table=m.table or "", column=m.column))
    elif m.between is not None and not any(map(_picked, (m.between.start, m.between.end))):
        start, end = (
            Moment(column=ColumnRef(table=p.table, column=p.column))
            for p in (m.between.start, m.between.end)
        )
        unit = m.between.unit
        number = Expression(
            elapsed=ElapsedTime(start=start, end=end, unit=unit, whole=unit != "day")
        )
    else:
        return m
    return m.model_copy(update={"column": None, "between": None, "expression": number})


def _read_of_a_row(e: Expression) -> Iterator[Expression]:
    """The numbers a row holds that `e` computes with."""
    for _, x in _walk(e):
        if isinstance(x, Expression) and (x.column or x.mapped or x.elapsed):
            yield x


def _close(measures: Sequence[Measure], table: str, number: Expression) -> list[Measure]:
    """The measures with `number` read, wherever they compute with it, as one whose values lie
    near one another. A condition keeps the rows it kept."""
    close = Expression(column=ColumnRef(table=table, column=_CLOSE))

    def read(_: str, x: Expression | Condition | ConditionTree, __: bool) -> Any:
        if not isinstance(x, Expression):
            return x
        return close if x == number else None

    return [m.model_copy(update={"expression": _rewritten(m.expression, read)}) for m in measures]


def _a_step_lost(measures: Sequence[Measure]) -> bool:
    """Whether of a figure made of others a step is lost to rounding on every set of rows it has
    a value on. On some alone it is a set's own: where a condition keeps every row of one, the
    average of those it keeps less that of all is nothing."""
    sets = [_in_doubles(measures, rows) for rows in _sets(measures, frozenset())]
    each = ([x for x in figure if x is not None] for figure in zip(*sets, strict=True))
    return any(told and all(x.lost for x in told) for told in each)


def _in_doubles(measures: Sequence[Measure], rows: _Read) -> list[_Double | None]:
    """What each figure made of others comes to on `rows`, made of each as a double holds it."""

    @cache
    def of(at: int) -> _Double | None:
        if (made := measures[at].derive) is not None:
            return _made(made, at, of, lambda n: _Double(Fraction(exact(n))))
        try:
            value = _figure(measures, at, rows)
        except Uncomputed:
            value = 1.0  # any number: it is none of those that lie near one another
        if value is None or not math.isfinite(value):
            return None
        return _Double(Fraction(value), Fraction(abs(value)) * _LAST_DIGIT)

    return [of(at) for at, m in enumerate(measures) if m.derive is not None]


@dataclass(frozen=True)
class _Double:
    """A number as a double holds it: what it is told as, how far from that it may be, and
    whether a step to it left nothing else."""

    told: Fraction
    off: Fraction = Fraction(0)
    lost: bool = False

    def _then(self, other: _Double, told: Fraction, off: Fraction) -> _Double:
        gone = told != 0 and off > _GONE * abs(told)
        return _Double(told, off, self.lost or other.lost or gone)

    def __bool__(self) -> bool:
        return self.told != 0

    def __add__(self, other: _Double) -> _Double:
        return self._then(other, self.told + other.told, self.off + other.off)

    def __sub__(self, other: _Double) -> _Double:
        return self._then(other, self.told - other.told, self.off + other.off)

    def __mul__(self, other: _Double) -> _Double:
        off = abs(self.told) * other.off + abs(other.told) * self.off
        return self._then(other, self.told * other.told, off)

    def __truediv__(self, other: _Double) -> _Double:
        told = self.told / other.told
        return self._then(other, told, (self.off + abs(told) * other.off) / abs(other.told))


def classes_alike(
    a: Labels,
    b: Labels,
    days: Set[Key] = frozenset(),
    unset: tuple[Iterable[str], Iterable[str]] = ((), ()),
) -> bool:
    """Two ways of naming a row's class put the same rows together, class for class, each pair
    called alike (one_name). High and low the other way round are two readings: told by the
    rows of each, not by its names alone. A class none of the rows made here is of is compared
    as it is written. `unset`: the classes each names and gives no limit, the same of both."""
    one, other = _by_name(a), _by_name(b)
    less, fewer = ({_called(n) for n in names} for names in unset)
    every = ({*one, *less}, {*other, *fewer})
    met: set[tuple[str, str]] = set()
    try:
        for rows in _sets([a, b], days):
            met |= {(_class(a, row), _class(b, row)) for row in rows.of("")} - {("", "")}
            if not all(one_name(x, y, *every) for x, y in met):
                return False
    except Uncomputed:
        met = set()
    left = [
        (x, y)
        for x in one.keys() - {x for x, _ in met}
        for y in other.keys() - {y for _, y in met}
        if one[x] == other[y]
    ]
    pairs = [*met, *left]
    of_none = [(x, y) for x in less for y in fewer if one_name(x, y, *every)]
    return (
        len(pairs) == len(one) == len(other)
        and {x for x, _ in pairs} == one.keys()
        and {y for _, y in pairs} == other.keys()
        and all(one_name(x, y, *every) for x, y in pairs)
        and len(of_none) == len(less) == len(fewer)
        and {x for x, _ in of_none} == less
        and {y for _, y in of_none} == fewer
    )


def one_name(x: str, y: str, one: Iterable[str], other: Iterable[str]) -> bool:
    """Whether a class two readings call `x` and `y` is called alike, `one` and `other` being
    what each calls all of its classes: the one's name is the other's, or holds it ("good",
    "good standing") and is no other class's own ("complete", of two that name "incomplete"
    as well)."""
    x, y = _called(x), _called(y)
    if x == y:
        return True
    held = x in y or y in x
    return held and x not in map(_called, other) and y not in map(_called, one)


def _by_name(labels: Labels) -> dict[str, list[Any]]:
    """The conditions of each class, by its name; none of the rest of the rows."""
    found: dict[str, list[Any]] = {}
    for branch in labels.branches:
        found.setdefault(_called(branch.label), []).append(canonical(branch.when))
    if labels.otherwise is not None:
        found.setdefault(_called(labels.otherwise), []).append(None)
    return found


def _called(name: str | None) -> str:
    return " ".join((name or "").casefold().split())


def _class(labels: Labels, row: Row) -> str:
    """What a row is called: the first of the classes it is of, "" of none."""
    found = next((b.label for b in labels.branches if _holds(b.when, row)), labels.otherwise)
    return _called(found)


def _shape(m: Measure) -> Any:
    return m.model_copy(update={"label": ""}).model_dump(mode="json", exclude_defaults=True)


def _alike(a: Any, b: Any, read: Callable[[Any, Row], Any], days: Set[Key]) -> bool:
    found = _on_rows(a, b, read, days)
    return bool(canonical(a) == canonical(b)) if found is None else found


def _on_rows(a: Any, b: Any, read: Callable[[Any, Row], Any], days: Set[Key]) -> bool | None:
    """Whether the two are one on every row made for them; None where a part of one is not
    computed here."""
    try:
        every = (row for rows in _sets([a, b], days) for row in rows.of(""))
        return all(_near(read(a, row), read(b, row)) for row in every)
    except Uncomputed:
        return None


def _near(a: Any, b: Any) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    return bool(a == b)


@dataclass
class _Column:
    """What a column is taken to hold: numbers unless words are named of it, or a time is read
    from it."""

    near: set[float] = field(default_factory=set)
    words: set[str] = field(default_factory=set)
    number: bool = False
    time: bool = False
    # The days a condition names of it.
    days: set[date] = field(default_factory=set)
    # Counted by its different values, or compared with another column: some rows hold the
    # same one, of the column or of the two.
    repeats: bool = False
    # Asked of whether it holds a value: some rows hold none.
    missing: bool = False


def _sets(read: Sequence[Any], days: Set[Key]) -> Iterator[_Rows]:
    """The sets of rows two calculations are computed on: those taken by chance, which tell most
    that are not one, and then those with the rows on which one condition decides."""
    for decided in (False, True):
        for seed in range(_SETS):
            yield _Rows(read, seed, days, decided)


class _Rows:
    """Rows for the columns `read` reads: one table's for a figure of a row, each table's own
    for figures of many. `decided`: those on which one of many conditions decides are among them."""

    def __init__(self, read: Iterable[Any], seed: int, days: Set[Key], decided: bool):
        self.seed, self._days, self._with_decided = seed, days, decided
        self._asked_on = _ASKED_ON[seed % len(_ASKED_ON)]
        self._parts = days.parts if isinstance(days, Dates) else {}
        self._columns: dict[Key, _Column] = {}
        # The days the times of a row are about, and the seconds two of them are held apart by.
        self._about: set[date] = set()
        self._apart = {0}
        self._far = {_APART}
        self._together: list[tuple[_Column, _Column]] = []
        # The computed numbers that are held against another.
        self._limits: list[NumbersCompared] = []
        self._tables: set[str] = set()
        self._read = list(read)
        for x in self._read:
            for _, m in _walk(x):
                self._see(m)
        for _ in self._together:  # what a time is compared with is one, and what that is with
            for one, other in self._together:
                one.time = other.time = any(x.time or (x.days and x.words) for x in (one, other))
        self._timed = any(c.time for c in self._columns.values())
        self._about |= {d for c in self._columns.values() if c.time for d in c.days}
        self._made: dict[str, list[Row]] = {}

    def _at(self, table: str | None, column: str) -> _Column:
        key = (table or "", column)
        if (part := self._parts.get(key)) is not None:
            self._at(table, part[0]).time = True
            self._apart |= {*_PARTS_APART[part[1].name]}
        return self._columns.setdefault(key, _Column())

    def _own(self, key: Key) -> Key:
        """The column a row holds what `key` is in: of a part of a date, the date's."""
        return (key[0], self._parts[key][0]) if key in self._parts else key

    def _see(self, m: Any) -> None:
        if isinstance(m, Expression) and m.column is not None:
            self._at(m.column.table, m.column.column).number = True
        elif isinstance(m, Condition | Mapped) and (m.table, m.column) in self._parts:
            self._see_part(m)
        elif isinstance(m, Mapped):
            self._at(m.table, m.column).words |= {str(n.value) for n in m.numbers}
        elif isinstance(m, DatePoint):
            self._at(m.table, m.column).time = True
        elif isinstance(m, Moment):
            self._see_moment(m)
        elif isinstance(m, ElapsedTime) and m.unit not in _SECONDS:
            self._far.add(_SOME * _LONGEST[m.unit])
        elif isinstance(m, Condition) and m.op in ("is null", "is not null"):
            self._at(m.table, m.column).missing = True
        elif isinstance(m, Condition):
            at = self._at(m.table, m.column)
            for v in m.value if isinstance(m.value, list) else [m.value]:
                if (day := day_of(v)) is not None:
                    at.days.add(day)
                if m.op in ("like", "not like"):
                    at.words |= _around(v)
                elif (n := _as_number(v)) is not None:
                    at.near |= {n}
                elif v:
                    at.words |= {v} if m.op in _NAMING else _in_order(v)
        elif isinstance(m, ColumnsCompared):
            one, other = (self._at(ref.table, ref.column) for ref in (m.column, m.other))
            one.repeats = other.repeats = True
            if not {(ref.table, ref.column) for ref in (m.column, m.other)} & self._parts.keys():
                self._together.append((one, other))
        elif isinstance(m, NumbersCompared):
            for side in (m.expression, m.other):
                if side is not None and m.value is not None and side.column is not None:
                    self._at(side.column.table, side.column.column).near |= {m.value}
            plain = m.expression.column is not None and m.value is not None
            if not plain and m not in self._limits:
                self._limits.append(m)
            self._see_length(m)
        elif isinstance(m, Measure):
            self._tables |= {m.table} if m.table is not None else set()
            for c in (m.column, m.by):
                if c is not None:
                    self._at(m.table, c)
            if m.column is not None and m.aggregation == "count_distinct":
                self._at(m.table, m.column).repeats = True
            elif m.column is not None and m.aggregation != "count":
                self._at(m.table, m.column).number = True

    def _see_part(self, m: Condition | Mapped) -> None:
        """What a part of a date is compared with, or read as a number by."""
        (own, part), at = self._parts[m.table, m.column], self._at(m.table, m.column)
        if isinstance(m, Mapped):
            told = [str(n.value) for n in m.numbers]
        elif m.op in ("is null", "is not null"):
            self._at(m.table, own).missing = True
            return
        else:
            told = [str(v) for v in (m.value if isinstance(m.value, list) else [m.value])]
        if not all(part.holds(v) for v in told) or getattr(m, "op", "") in ("like", "not like"):
            raise Uncomputed("a part as it is written")
        if part.number:
            at.near |= {float(v) for v in told}
        else:
            at.words |= {*told}

    def _see_moment(self, m: Moment) -> None:
        if m.column is not None:
            self._at(m.column.table, m.column.column).time = True
        elif m.day is not None or m.today:
            self._about.add(m.day_on(self._asked_on) or self._asked_on)
        # The first that has a value is the second where the first has none.
        for x in m.first_of[:-1]:
            for table, column in x.columns():
                self._at(table, column).missing = True

    def _see_length(self, m: NumbersCompared) -> None:
        """How far apart two times are held to be. A number made of the time between them
        ("minutes / 60") may be told in any unit; one held against a column is, at times, just
        what that holds."""
        for side, against in ((m.expression, m.other), (m.other, m.expression)):
            read = [side] if side is not None else []
            timed = [x for s in read for _, x in _walk(s) if isinstance(x, ElapsedTime)]
            if not timed:
                continue
            told = [abs(m.value)] if m.value is not None else []
            if against is not None and against.column is not None:
                told = [1.0, 2.0]
                self._at(against.column.table, against.column.column).near |= set(told)
            alone = side is not None and side.elapsed is not None
            units = {x.unit for x in timed} | (set() if alone else set(_SECONDS))
            self._apart |= {round(n * _LONGEST[unit]) for n in told for unit in units}

    def of(self, table: str) -> list[Row]:
        """The rows of `table`: every column named in the calculations is on each (one of
        another table is read through its join, one value for the row)."""
        if table not in self._made:
            order = sorted(self._columns.keys() - self._parts.keys())
            at = random.Random(f"{self.seed}|{table}")
            # (As many more in each set, so a share of the rows is told from their number.)
            count = _ROWS + self.seed + _FOR_EACH * (len(self._apart) - 1)
            rows = [self._row(order, at) for _ in range(count)]
            made = [x for m in self._limits for x in _at_limit(m, rows, at, self._limits)]
            if self._with_decided and (table or self.seed < _DECIDED):
                made += self._decided(rows, at, _TIMES if table else 1)
            tables = sorted({t for t, _ in order} | self._tables | {table})
            while (len(rows) + len(made)) % len(tables) != tables.index(table):
                made.append(self._row(order, at))
            self._made[table] = rows + made
        return self._made[table]

    def _groups(self) -> list[tuple[_So, _So]]:
        """The groups of conditions of what is read, those that say the same in another order
        one, with how it is around each."""
        within: set[str] = set()
        every = (group for x in self._read for group in _groups_of(x, (), within))
        said = {
            tuple(frozenset((c.said, c.holds, c.near) for c in x) for x in group): group
            for group in every
        }
        return list(said.values())

    def _decided(self, rows: Sequence[Row], at: random.Random, times: int) -> list[Row]:
        """For each group of conditions a row on which any one of them alone decides, and those
        beside it (`_beside`). What none of the conditions reads is as one of `rows` has it. Each
        is there up to `times`, so that the rows of one value and those of another are not
        counted as many."""
        made: list[Row] = []
        base = rows[0]
        # (Those within a condition first: where they are all so, a flag of them is set, and no
        # one column changed alone sets it.)
        for around, each in reversed(self._groups()):
            so = (*around, *each)
            # (What is not computed here is told where the rows are read.)
            with suppress(Uncomputed):
                base = self._brought_to(so, max((rows[0], base), key=_done(so)))
                read = {self._own(key) for c in so for key in c.columns}
                told = [{key: row[key] for key in read} for row in self._beside(base, each, so)]
                made += [at.choice(rows) | one for one in told for _ in range(at.randint(1, times))]
        return made

    def _beside(self, base: Row, each: _So, so: _So) -> list[Row]:
        """A row, and those with one column of the group `each` holding another of the values that
        tell its readings apart."""
        there = [base]
        for key in sorted({key for c in each for key in c.columns}):
            there += [self._with(key, x, base, so) for x in self._named(key)]
            for c in each:
                others = [x for x in so if x is not c]
                there += [self._with(key, x, base, others) for x in self._passed(key, base, c)]
        return there

    def _with(self, key: Key, x: Value, row: Row, so: Iterable[_Stated]) -> Row:
        """`row` with `x` in a column, and the others changed that a condition of `so` holds
        against that one and that no longer do (of a stay from the first of May, the day it ended
        where it is to be of a week)."""
        there = row | {key: x}
        if key not in self._parts:
            held = [c for c in so if key in c.columns and 1 < len(c.columns) <= _FEW]
        else:
            # The date it is of is moved, and with it what others say of that: one of the days that
            # have it is as they say, what is said of the part itself being as it is there.
            so = [
                c if key not in c.columns or c.done(there) == 1 else replace(c, holds=not c.holds)
                for c in so
            ]
            held, own = [c for c in so if self._reads(c, key)], self._own(key)
            there = max((row | {own: t} for t in self._where(key, x, row)), key=_done(held))
        return there if all(c.done(there) == 1 for c in held) else self._brought_to(so, there, key)

    def _reads(self, c: _Stated, key: Key) -> bool:
        """Whether a condition reads a column, or a part of the date it is or is a part of."""
        return self._own(key) in map(self._own, c.columns)

    def _where(self, key: Key, x: Value, row: Row) -> list[Value]:
        """The times a date is moved to for the part `key` of it to be `x`: the nearest, and the
        next before that and after it where it is so again."""
        near = (row | {key: x})[self._own(key)]
        return [near, *_again(near, self._parts[key][1])] if isinstance(near, _Time) else [near]

    def _moved(self, key: Key, x: Value, row: Row) -> list[Row]:
        """`row` with `x` in a column; of a time, with every other of its times as much later or
        earlier too: what is said of how far apart they are is as it was."""
        there, was = row | {key: x}, row[key]
        if not isinstance(x, _Time) or not isinstance(was, _Time):
            return [there]
        by = x - was
        times = {k: t for k, t in row.items() if isinstance(t, _Time) and k != key}
        return [
            there,
            there
            | {
                k: _Day((t + by) // _DAY * _DAY) if isinstance(t, _Day) else _Time(t + by)
                for k, t in times.items()
            },
        ]

    def _brought_to(self, so: Iterable[_Stated], row: Row, but: Key | None = None) -> Row:
        """`row`, the columns that keep it from being as `so` says changed one at a time (the
        times of a row together as well), each to what brings about the most of what is said:
        as near as that comes. `but`: the one that stays as it is."""
        for _ in range(_PASSES):
            short = {key for c in so if c.done(row) < 1 for key in c.columns} - {but}
            for key in sorted(short):
                own = self._own(key)
                of = [c for c in so if self._reads(c, key)]
                held = [*self._named(key), *(x for c in of for x in self._passed(key, row, c))]
                if key in self._parts:  # it is another where the date is moved
                    held = [t for x in held for t in self._where(key, x, row)]
                if self._columns[own].time and but is None:
                    of = [c for c in so if any(self._timely(k) for k in c.columns)]
                    tried = [*(there for x in held for there in self._moved(own, x, row)), row]
                else:
                    tried = [*(row | {own: x} for x in held), row]
                row = max(tried, key=_done(of))
        return row

    def _timely(self, key: Key) -> bool:
        return self._columns[self._own(key)].time

    def _named(self, key: Key) -> list[Value]:
        """What a column may hold that tells one condition on it alone from another: each value
        one names and one that none does, and what is on both sides of each number and day."""
        column = self._columns[key]
        found: list[Value] = [None] if column.missing else []
        if key in self._parts:
            named = [*sorted(column.near), *sorted(column.words)]
            found += dict.fromkeys(x for v in named for x in _next_to(self._parts[key][1], v))
        elif column.time:
            days = [day.toordinal() * _DAY for day in sorted(column.days)]
            found += self._as_times(key, (day + n for day in days for n in (-1, 0, _DAY)))
        elif column.words and not column.number:
            found += [*sorted(column.words), *map(str, sorted(column.near)), _NONE_NAMED]
        else:
            found += [n + d for n in sorted(column.near) for d in (-0.01, 0.0, 0.01)]
        return found

    def _passed(self, key: Key, row: Row, c: _Stated) -> list[Value]:
        """What a column may hold on both sides of where what `c` computes with it, or holds it
        against, is passed, the rest of the row being as it is."""
        found: list[Value] = []
        for m, read in c.limits:
            if key not in read:
                continue
            if key in self._parts:
                found += self._parts_told(m, key, row)
            elif self._columns[key].time:
                found += self._as_times(key, self._times_told(m, key, row))
            else:
                found += self._numbers_told(m, key, row)
        return found

    def _as_times(self, key: Key, told: Iterable[int]) -> Iterable[Value]:
        """The times a column holds of those told, each once: of one of days, their days."""
        of_days = key in self._days
        return dict.fromkeys(_Day(t // _DAY * _DAY) if of_days else _Time(t) for t in told)

    def _times_told(self, m: NumbersCompared | ColumnsCompared, key: Key, row: Row) -> list[int]:
        """The times on both sides of where a time of the row, held against another or in a number
        held against one, passes it."""
        if isinstance(m, ColumnsCompared):
            of = _other_of(m, key)
            other, step = _at_time(row[of]), _DAY if self._days & {key, of} else 1
            return [] if other is None else [other - step, other, other + step]
        about = [day.toordinal() * _DAY for day in self._about]
        about += [t for x in row.values() if (t := _at_time(x)) is not None]
        return _when_passed(m, row, key, _DAY if key in self._days else 1, about)

    def _numbers_told(
        self, m: NumbersCompared | ColumnsCompared, key: Key, row: Row
    ) -> list[Value]:
        """The values on both sides of where a column, held against another or in a number held
        against one, passes it; as `_at_limit` has them."""
        if isinstance(m, ColumnsCompared):
            other = row[_other_of(m, key)]
            return [other + n for n in (-1.0, 0.0, 1.0)] if isinstance(other, float) else [other]
        # (A word is in a number by what each word is told as: `_named`.)
        of_words = self._columns[key].words and not self._columns[key].number
        x = None if of_words else _where_passed(m, row, key)
        return [] if x is None else [v for v, _ in _about_limit(m, row, key, x, self._limits)]

    def _parts_told(self, m: NumbersCompared | ColumnsCompared, key: Key, row: Row) -> list[Value]:
        """What a part of a date can be on both sides of where it, held against another column or
        in a number held against one, passes it."""
        part = self._parts[key][1]
        if isinstance(m, ColumnsCompared):
            return _next_to(part, row[_other_of(m, key)])
        if not part.number:
            return []
        year = _number(Expression(column=ColumnRef(table=key[0], column=key[1])), row) or 2000
        of = range(int(year) - 3, int(year) + 4) if part.name == "year" else _all_of(part)
        sides: list[tuple[Value, float]] = []
        for x in map(float, of):
            a, b = _held_against(m, row | {key: x})
            sides += [] if a is None or b is None else [(x, a - b)]
        found: list[Value] = []
        for (one, under), (other, above) in pairwise(sides):
            if (under > 0) != (above > 0) or (under >= 0) != (above >= 0):
                found += [one, other]
        return found

    def _row(self, order: Sequence[Key], at: random.Random) -> Row:
        times: list[int] = []
        if self._timed:
            day = at.choice(sorted(self._about) or [_TODAY])
            times.append(day.toordinal() * _DAY + at.randrange(_DAY))
        row: Row = {key: self._value(key, at, times) for key in order}
        row[_ASKED] = float(self._asked_on.toordinal())
        if self._parts:
            row = _Dated(row, self._days, self._parts)
            for key in sorted(self._columns.keys() & self._parts.keys()):
                named = self._named(key) if row[self._own(key)] is not None else []
                if named and at.random() < _PART_TOLD:
                    row = row | {key: at.choice(named)}
        return row

    def _value(self, key: Key, at: random.Random, times: list[int]) -> Value:
        """What a row holds in a column. `times`: its own moment, and the times it holds."""
        column = self._columns[key]
        if key[1] == _CLOSE:
            return _FAR + at.uniform(-_NEAR, _NEAR)
        if column.missing and at.random() < _MISSING:
            return None
        if column.time:
            held = at.choice([1, -1]) * at.choice(sorted(self._apart))
            some = at.choice([-1, 0, 1, *(at.randrange(-n, n) for n in sorted(self._far))])
            times.append(at.choice(times) + held + some)
            return _Day(times[-1] // _DAY * _DAY) if key in self._days else _Time(times[-1])
        if column.words and not column.number:
            return at.choice([*sorted(column.words), *map(str, sorted(column.near)), _NONE_NAMED])
        near = [n + d for n in sorted(column.near) for d in (-1.0, -0.01, 0.0, 0.01, 1.0)]
        if column.repeats:
            return at.choice([*near, *_SIZES])
        size = at.choice(_SIZES) * at.uniform(0.5, 1.5)
        spread = [size, size, -size]
        return at.choice([*near, *spread] if near else spread)


def _at_limit(
    m: NumbersCompared, rows: Sequence[Row], at: random.Random, every: Sequence[NumbersCompared]
) -> Iterator[Row]:
    """Some of `rows`, each with another number in a column `m` computes with: the one that makes
    what it computes just what that is held against, one a little under and one a little over
    (`_about_limit`); none where nothing tried does."""
    named = (x.column for _, x in _walk(m) if isinstance(x, Expression) and x.column)
    columns = sorted({(c.table, c.column) for c in named})
    if isinstance(rows[0], _Dated):  # a part of a date is one of a few whole numbers
        columns = [key for key in columns if key not in rows[0].parts]
    for row in at.sample(rows, _AT_EACH):
        tried = ((key, _where_passed(m, row, key)) for key in at.sample(columns, len(columns)))
        found = next(((key, x) for key, x in tried if x is not None), None)
        if found is not None:
            yield from (there for _, there in _about_limit(m, row, *found, every))


def _about_limit(
    m: NumbersCompared, row: Row, key: Key, x: float, every: Sequence[NumbersCompared]
) -> Iterator[tuple[float, Row]]:
    """Of a column that holds `x` where the number `m` computes passes what it is held against:
    that, a little less and a little more, each with the row that holds it, but for one on which
    one of `every` such number is told of by how it is computed (`_told`). (Where the number only
    jumps from one side to the other, at a step or a divisor of 0, no row is just there.)"""
    for beside in (0, -_BESIDE, _BESIDE):
        # (A step over 4 and one under that is 4 again, not 3.999999999995.)
        held = float(f"{round(x + beside * (abs(x) + 1), 9):.9g}") if beside else x
        there = row | {key: held}
        if (beside or _just_at(m, there)) and all(_told(each, there) for each in every):
            yield held, there


def _where_passed(m: NumbersCompared, row: Row, key: Key) -> float | None:
    """What `key` holds where the number `m` computes passes what it is held against, the rest of
    the row being as it is; None where nothing tried comes to either side of it."""

    def over(x: float) -> float | None:
        a, b = _held_against(m, row | {key: x})
        return None if a is None or b is None else a - b

    for (low, under), (high, above) in pairwise((x, over(x)) for x in _TRIED):
        if under is None or above is None or low * high < 0 or (under > 0) == (above > 0):
            continue
        # Most pass it where a line from the one to the other does, the rest where halving
        # between them comes to.
        found = low - under * (high - low) / (above - under)
        while not _just_at(m, row | {key: found}):
            found = (low + high) / 2
            now = over(found)
            if now is None or found in (low, high):
                break
            low, high = (found, high) if (now > 0) == (under > 0) else (low, found)
        # (As it would be written: 80, not 80.00000000000001.)
        written = float(f"{found:.12g}")
        return written if _just_at(m, row | {key: written}) else found
    return None


def _when_passed(
    m: NumbersCompared, row: Row, key: Key, step: int, about: Iterable[int]
) -> list[int]:
    """The times `key` may hold, each two `step` apart, between which what `m` computes comes to
    what it is held against, and between which it is past it, the rest of the row being as it
    is. None where nothing tried is on either side."""

    def over(at: int) -> float | None:
        a, b = _held_against(m, row | {key: _Day(at) if step == _DAY else _Time(at)})
        return None if a is None or b is None else a - b

    days = [sign * n for n in _DAYS_TRIED for sign in (1, -1)]
    tried = sorted({(t // step + n * _DAY // step) * step for t in about for n in days})
    sides = [(at, x) for at in tried if (x := over(at)) is not None]
    found: list[int] = []
    for past in (_COMPARED[">"], _COMPARED[">="]):
        for (low, under), (high, above) in pairwise(sides):
            if past(under, 0) == past(above, 0):
                continue
            while high - low > step:
                half = low + (high - low) // step // 2 * step
                now = over(half)
                if now is None:
                    break
                low, high = (half, high) if past(now, 0) == past(under, 0) else (low, half)
            found += [low, high]
            break
    return found


class _Dated(dict[Key, Value]):
    """A row that holds dates parts of which are read. Such a part is what the date has of it, and
    a row with another is the one whose date is moved there."""

    def __init__(
        self, held: Mapping[Key, Value], days: Set[Key], parts: Mapping[Key, tuple[str, DatePart]]
    ):
        super().__init__(held)
        self.days, self.parts = days, parts

    def __missing__(self, key: Key) -> Value:
        own, part = self.parts[key]
        held = self[key[0], own]
        return _part_of(held, part) if isinstance(held, _Time) else None

    def __or__(self, other: Mapping[Key, Value]) -> _Dated:  # type: ignore[override]
        row = _Dated(self, self.days, self.parts)
        for key, x in other.items():
            if key not in self.parts:
                row[key] = x
                continue
            own, part = (key[0], self.parts[key][0]), self.parts[key][1]
            held = row[own]
            now = held if isinstance(held, _Time) else _Time(_TODAY.toordinal() * _DAY)
            there = None if x is None else _moved_to(now, part, x)
            row[own] = _Day(there // _DAY * _DAY) if there and own in self.days else there
        return row


def _part_of(held: _Time, part: DatePart) -> float | str:
    """What a part of a date is at a time (definition table date.part)."""
    day, clock = date.fromordinal(held // _DAY), held % _DAY
    match part.name:
        case "date":
            return day.isoformat()
        case "year_month":
            return f"{day.year:04d}-{day.month:02d}"
        case "time_of_day":
            return f"{clock // 3_600:02d}:{clock % 3_600 // 60:02d}"
        case "year":
            return float(day.year)
        case "quarter_of_year":
            return float((day.month + 2) // 3)
        case "month_of_year":
            return float(day.month)
        case "day_of_month":
            return float(day.day)
        case "days_left_in_month":
            return float(monthrange(day.year, day.month)[1] - day.day)
        case "day_of_week":
            return float(day.isoweekday())
        case _:
            return float(clock // 3_600)


def _moved_to(held: _Time, part: DatePart, x: float | str) -> _Time:
    """The time near `held` whose part `x` is: of the same day where the part is of the time of
    day, else at the same time of one near it. `held` itself where no day has such a part."""
    if not part.holds(x if isinstance(x, str) else f"{x:g}"):
        return held
    day, clock = date.fromordinal(held // _DAY), held % _DAY
    months = day.year * 12 + day.month - 1
    n = int(x) if isinstance(x, float) else 0
    match part.name:
        case "hour_of_day":
            clock = n * 3_600 + clock % 3_600
        case "time_of_day":
            hour, minute = str(x).split(":")
            clock = int(hour) * 3_600 + int(minute) * 60 + clock % 60
        case "date":
            day = date.fromisoformat(str(x))
        case "day_of_week":
            day = date.fromordinal(day.toordinal() + n - day.isoweekday())
        case "day_of_month" | "days_left_in_month":
            # (Of the months that have so many days, this one or the next.)
            last = part.name == "days_left_in_month"
            ends = [(m, monthrange(m // 12, m % 12 + 1)[1]) for m in range(months, months + 3)]
            month, end = next((m, e) for m, e in ends if (n < e if last else n <= e))
            day = date(month // 12, month % 12 + 1, end - n if last else n)
        case _:
            if part.name == "year_month":
                year, month = map(int, str(x).split("-"))
                months = year * 12 + month - 1
            elif part.name == "year":
                months = n * 12 + day.month - 1
            elif part.name == "quarter_of_year":
                months = day.year * 12 + (n - 1) * 3 + (day.month - 1) % 3
            else:
                months = day.year * 12 + n - 1
            end = monthrange(months // 12, months % 12 + 1)[1]
            day = date(months // 12, months % 12 + 1, min(day.day, end))
    return _Time(day.toordinal() * _DAY + clock)


def _again(held: _Time, part: DatePart) -> list[Value]:
    """The times next before `held` and next after it at which a part of it is the same: the same
    hour of the day before, the month a year on. None of a part that never is again."""
    months, days = _PARTS_AGAIN.get(part.name, (0, 0))
    found: list[Value] = []
    for sign in (-1, 1) if months or days else ():
        there = _Time(held + sign * days * _DAY)
        if months:
            day = date.fromordinal(held // _DAY)
            at = day.year * 12 + day.month - 1 + sign * months
            there = _moved_to(held, PARTS["year_month"], f"{at // 12:04d}-{at % 12 + 1:02d}")
        found.append(_moved_to(there, part, _part_of(held, part)))
    return found


def _all_of(part: DatePart) -> range:
    return range(part.least, part.most + 1)


def _next_to(part: DatePart, x: Value) -> list[Value]:
    """A value of a part of a date, with the ones before it and after it, of those it can be."""
    if x is None or not part.holds(x if isinstance(x, str) else f"{x:g}"):
        return []
    if not isinstance(x, str):
        return [n for n in (x - 1, x, x + 1) if part.least <= n <= part.most]
    if part.name == "time_of_day":
        at = int(x[:2]) * 60 + int(x[3:])
        return [f"{n // 60:02d}:{n % 60:02d}" for n in (at - 1, at, at + 1) if 0 <= n < 1440]
    if part.name == "year_month":
        months = int(x[:4]) * 12 + int(x[5:]) - 1
        return [f"{n // 12:04d}-{n % 12 + 1:02d}" for n in (months - 1, months, months + 1)]
    day, last = date.fromisoformat(x).toordinal(), date.max.toordinal()
    return [date.fromordinal(n).isoformat() for n in (day - 1, day, day + 1) if 0 < n <= last]


def _other_of(m: ColumnsCompared, key: Key) -> Key:
    one, other = ((ref.table, ref.column) for ref in (m.column, m.other))
    return other if key == one else one


def _just_at(m: NumbersCompared, row: Row) -> bool:
    a, b = _held_against(m, row)
    return a is not None and b is not None and math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12)


def _told(m: NumbersCompared, row: Row) -> bool:
    """Whether the number `m` computes is just what it is held against, or further from it than
    a hair: that near, it is on one side of it computed one way, and on the other another."""
    a, b = _held_against(m, row)
    near = a is not None and b is not None and math.isclose(a, b, rel_tol=1e-7, abs_tol=1e-7)
    return not near or _just_at(m, row)


def _held_against(m: NumbersCompared, row: Row) -> tuple[float | None, float | None]:
    return _number(m.expression, row), m.value if m.other is None else _number(m.other, row)


@dataclass(frozen=True)
class _Stated:
    """A condition, and whether it is to hold. `said`: what it says, as written; `columns`:
    those it reads; `limits`: what in it holds a number computed, or one column, against
    another, each with the columns computed with; `near`: a number held against another is to be
    as near to that as it comes."""

    of: Condition | ConditionTree
    holds: bool
    said: str
    columns: Set[Key]
    limits: Sequence[tuple[NumbersCompared | ColumnsCompared, Set[Key]]]
    near: bool = False

    def done(self, row: Row) -> float:
        """How much of it is so on a row: 1, all of it."""
        so = _so_far(self.of, self.holds, row)
        return (so + _nearness(self.of, row)) / 2 if self.near else so


# Conditions beside one another, or around those.
_So = tuple[_Stated, ...]


def _done(so: Iterable[_Stated]) -> Callable[[Row], float]:
    """How many of the conditions are as said on a row."""
    each = tuple(so)
    return lambda row: sum(c.done(row) for c in each)


def _stated(c: Condition | ConditionTree, holds: bool) -> _Stated:
    held = (m for _, m in _walk(c) if isinstance(m, NumbersCompared | ColumnsCompared))
    limits = [(m, _columns_of(m, (ColumnRef,))) for m in held]
    return _Stated(c, holds, c.model_dump_json(exclude_defaults=True), _columns_of(c), limits)


def _groups_of(read: Any, around: _So, within: set[str]) -> Iterator[tuple[_So, _So]]:
    """The conditions of `read` that stand beside one another: how it is `around` them for them
    to decide anything, and how each of them is while another decides (`_parts`). `within`: the
    numbers held against another that were looked into: one that stands in several conditions
    (a score, and the classes by it) is once."""
    if isinstance(read, Measure):
        kept = tuple(_stated(c, True) for c in read.filters)
        yield from _group(kept, around, within)
        if read.expression is not None:
            yield from _groups_of(read.expression, (*around, *kept), within)
    elif isinstance(read, Labels | Case):
        for branch in read.branches:  # each of the rows that none before it is of
            yield from _group((_stated(branch.when, True),), around, within)
            if isinstance(branch, CaseBranch):
                kept = (*around, _stated(branch.when, True))
                yield from _groups_of(branch.then, kept, within)
            around = (*around, _stated(branch.when, False))
        if isinstance(read, Case) and read.otherwise is not None:
            yield from _groups_of(read.otherwise, around, within)
    elif isinstance(read, Condition | ConditionTree):
        yield from _group((_stated(read, True),), around, within)
    elif isinstance(read, Expression):
        rounded = None if read.rounded is None else read.rounded.of
        for x in (read.left, read.right, read.sqrt, rounded, *read.applied_to(), read.case):
            if x is not None:
                yield from _groups_of(x, around, within)


def _group(each: _So, around: _So, within: set[str]) -> Iterator[tuple[_So, _So]]:
    """The group `each`, and those within it; one tree alone is the group of its parts."""
    if len(each) == 1 and (parts := _parts(each[0].of)):
        yield from _group(parts, around, within)
        return
    if each:
        yield around, each
    for i, c in enumerate(each):
        beside = (*around, *each[:i], *each[i + 1 :])
        if parts := _parts(c.of):
            yield from _group(parts, beside, within)
        elif isinstance(c.of, ConditionTree) and (held := c.of.compared) is not None:
            # (A part of a number decides where the rest brings that just to one side or the other.)
            near = [replace(c, holds=holds, near=True) for holds in (True, False)]
            for side in (held.expression, held.other):
                said = "" if side is None else side.model_dump_json(exclude_defaults=True)
                if said not in within:
                    within.add(said)
                    for just in near:
                        yield from _groups_of(side, (*beside, just), within)


def _parts(c: Condition | ConditionTree) -> _So:
    """The conditions a tree is made of, each as it is while another of them decides: all of an
    all-of hold, and none of an any-of or a none-of."""
    return tuple(_stated(x, holds) for x, holds in _as_parts(c))


def _as_parts(c: Condition | ConditionTree) -> list[tuple[Condition | ConditionTree, bool]]:
    if isinstance(c, Condition):
        return []
    return [(x, bool(c.all_of)) for x in c.all_of or c.any_of or c.none_of]


def _so_far(c: Condition | ConditionTree, holds: bool, row: Row) -> float:
    parts = _as_parts(c)
    if isinstance(c, Condition) or not parts:
        return 1.0 if _holds(c, row) == holds else _nearness(c, row) / 2
    each = [_so_far(x, holds != bool(c.none_of), row) for x, _ in parts]
    return sum(each) / len(each) if holds != bool(c.any_of) else max(each)


def _nearness(c: Condition | ConditionTree, row: Row) -> float:
    """How near a number held against another is to that: 1 just at it, 0 of any other condition."""
    held = None if isinstance(c, Condition) else c.compared
    a, b = (None, None) if held is None else _held_against(held, row)
    return 0.0 if a is None or b is None else 1 / (1 + abs(a - b))


def _columns_of(
    m: Any, of: tuple[type[Condition | ColumnRef | Mapped], ...] = (Condition, ColumnRef, Mapped)
) -> Set[Key]:
    """The columns a condition, or what one holds against another, reads."""
    return {(x.table, x.column) for _, x in _walk(m) if isinstance(x, of)}


class _Read(Protocol):
    """What figures are computed on: the rows of a table."""

    def of(self, table: str) -> list[Row]: ...


@dataclass(frozen=True)
class _Things:
    """The rows of the table "over": one for each of some things the rows of a table are of,
    holding what its figures come to on the rows it has."""

    rows: _Rows
    figures: Sequence[Measure]
    seed: int

    def of(self, table: str) -> list[Row]:
        if table != "over":
            raise Uncomputed("rows beside those of each thing")
        each = [_OfOne(self.rows, thing, self.seed) for thing in range(len(_OF_EACH))]
        return [
            {("over", f"m{i}"): _figure(self.figures, i, own) for i in range(len(self.figures))}
            for own in each
            if all(own.of(m.table) for m in self.figures if m.table)
        ]


@dataclass(frozen=True)
class _OfOne:
    """The rows of one thing. Which thing a row is of goes by its place, so that two
    calculations gather the same rows."""

    rows: _Rows
    thing: int
    seed: int

    def of(self, table: str) -> list[Row]:
        rows = self.rows.of(table)
        at = random.Random(f"{self.seed}|{table}|things")
        whose = at.choices(range(len(_OF_EACH)), weights=_OF_EACH, k=len(rows))
        return [row for row, thing in zip(rows, whose, strict=True) if thing == self.thing]


def _as_number(value: Any) -> float | None:
    try:
        found = float(value)
    except TypeError, ValueError:
        return None
    return found if math.isfinite(found) else None


def _number(e: Expression, row: Row) -> float | None:
    if e.number is not None:
        return float(e.number)
    if e.column is not None:
        return _as_number(row[e.column.table, e.column.column])
    if e.mapped is not None:
        held = row[e.mapped.table, e.mapped.column]
        given = (
            (_as_number(n.value) if isinstance(held, float) else str(n.value), n.number)
            for n in e.mapped.numbers
        )
        found = next((number for value, number in given if value == held), None)
        found = e.mapped.otherwise if found is None else found
        return None if found is None else float(found)
    if e.elapsed is not None:
        start, end = (_moment(m, row) for m in (e.elapsed.start, e.elapsed.end))
        return _lasted(start, end, e.elapsed.unit, e.elapsed.whole)
    if e.sqrt is not None:
        x = _number(e.sqrt, row)
        return math.sqrt(x) if x is not None and x >= 0 else None
    if e.applied is not None:
        return function_of(e.applied.name, [_number(x, row) for x in e.applied_to()])
    if (r := e.rounded) is not None:
        x = _number(r.of, row)
        read = None if x is None else as_written(x)
        return None if read is None else float(brought_to(read, r.way, exact(r.unit)))
    if e.case is not None:
        for branch in e.case.branches:
            if _holds(branch.when, row):
                return _number(branch.then, row)
        return None if e.case.otherwise is None else _number(e.case.otherwise, row)
    if e.op is None or e.left is None or e.right is None:
        raise Uncomputed("definition")
    a, b = _number(e.left, row), _number(e.right, row)
    if a is None or b is None:
        return None
    if e.op == "+":
        return a + b
    if e.op == "-":
        return a - b
    if e.op == "*":
        return a * b
    return None if b == 0 else a / b


_COMPARED: dict[str, Callable[[Any, Any], bool]] = {
    "=": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
}


def _picked(p: DatePoint) -> bool:
    return bool(p.pick or p.filters or p.per)


def _between(between: Between, row: Row) -> float | None:
    """The time between two dates of a row; not one picked among other rows."""
    ends = (between.start, between.end)
    if any(map(_picked, ends)):
        raise Uncomputed("picked date")
    start, end = (_at_time(row[p.table, p.column]) for p in ends)
    return _lasted(start, end, between.unit, whole=True)


def _moment(m: Moment, row: Row) -> int | None:
    """The seconds to a moment of the row (definition table expression.elapsed)."""
    if m.column is not None:
        return _at_time(row[m.column.table, m.column.column])
    if not m.among:
        asked_on = row[_ASKED]
        assert isinstance(asked_on, float)
        day = m.day_on(date.fromordinal(int(asked_on)))
        assert day is not None  # it is a day, or counted from the one asked on
        return day.toordinal() * _DAY
    each = [_moment(x, row) for x in m.among]
    held = [x for x in each if x is not None]
    if m.first_of:
        return held[0] if held else None
    if len(held) < len(each):
        return None
    return max(held) if m.latest_of else min(held)


def _at_time(held: Value) -> int | None:
    return held if isinstance(held, _Time) else None


def _lasted(start: int | None, end: int | None, unit: str, whole: bool) -> float | None:
    """How long it is from one time to another; days, months and years by their dates, `whole`
    units toward 0."""
    if start is None or end is None:
        return None
    if unit == "day":
        return float(end // _DAY - start // _DAY)
    if unit in COUNTED_BY_DATE:
        return _gone_by(start // _DAY, end // _DAY, 12 if unit == "year" else 1)
    apart = (end - start) / _SECONDS[unit]
    return float(math.trunc(apart)) if whole else apart


def _gone_by(start: int, end: int, months: int) -> float | None:
    """How many times so many months are over from one day to another, below 0 where the end is
    first: a month on the day of the month it began, or on the last of one that has no such
    day. None of a day before or after all a calendar has."""
    if not date.min.toordinal() <= min(start, end) <= max(start, end) <= date.max.toordinal():
        return None
    a, b = (date.fromordinal(n) for n in sorted((start, end)))
    over = b.day >= a.day or b.day == monthrange(b.year, b.month)[1]
    n = (12 * (b.year - a.year) + b.month - a.month - (not over)) // months
    return float(n if start <= end else -n)


def _holds(c: Condition | ConditionTree, row: Row) -> bool:
    if isinstance(c, Condition):
        return _condition(c, row[c.table, c.column])
    if c.all_of:
        return all(_holds(x, row) for x in c.all_of)
    if c.any_of:
        return any(_holds(x, row) for x in c.any_of)
    if c.none_of:
        return not any(_holds(x, row) for x in c.none_of)
    if c.compared is not None:
        a, b = _held_against(c.compared, row)
        if a is None or b is None:
            return False
        # (0.1 + 0.2 is 0.3, whatever order it is computed in.)
        return _COMPARED[c.compared.op](b if _near(a, b) else a, b)
    if c.columns is not None:
        one, two = (row[x.table, x.column] for x in (c.columns.column, c.columns.other))
        if isinstance(one, _Time) and isinstance(two, _Time):
            by = _DAY if isinstance(one, _Day) or isinstance(two, _Day) else 1
            return _COMPARED[c.columns.op](one // by, two // by)
        # (One of them compared with a day holds words where the other holds numbers.)
        return one is not None and two is not None and _COMPARED[c.columns.op](*_paired(one, two))
    raise Uncomputed("condition")


def _condition(c: Condition, held: Value) -> bool:
    if c.op == "is null":
        return held is None
    if c.op == "is not null":
        return held is not None
    if c.code_set is not None:
        raise Uncomputed(c.op)
    if held is None:  # in no comparison's rows, in a complement's
        return c.op in ("!=", "not in", "not like")
    values = c.value if isinstance(c.value, list) else [c.value]
    if len(values) < (2 if c.op == "between" else 1):
        raise Uncomputed("too few values")
    if isinstance(held, _Time):
        pairs = [(held // _DAY, _the_day(c.op, v)) for v in values]
    elif c.op in ("like", "not like"):
        return any(_like(v, str(held)) for v in values) == (c.op == "like")
    else:
        pairs = [_paired(held, v) for v in values]
    if c.op == "in":
        return any(a == b for a, b in pairs)
    if c.op == "not in":
        return all(a != b for a, b in pairs)
    if c.op == "between":
        return pairs[0][0] >= pairs[0][1] and pairs[1][0] <= pairs[1][1]
    return _COMPARED[c.op](*pairs[0])


def _the_day(op: str, value: str) -> int:
    """The day a condition holds a time against; a time of day, or a pattern, is another's."""
    day = day_of(value)
    if day is None or len(value) > 10 or op in ("like", "not like"):
        raise Uncomputed("a time as it is written")
    return day.toordinal()


def _like(pattern: str, held: str) -> bool:
    """SQL's LIKE: % any run of characters, _ any one."""
    each = {"%": ".*", "_": "."}
    shape = "".join(each.get(c) or re.escape(c) for c in pattern)
    return re.fullmatch(shape, held, re.DOTALL) is not None


def _in_order(value: str) -> set[str]:
    """The text a column is held against by their order, and one after it: of a day the next.
    (What none names comes before every text.)"""
    if (day := day_of(value)) is None or len(value) > 10:
        return {value, f"{value}o"}
    return {value, str(date.fromordinal(day.toordinal() + 1))}


def _around(pattern: str) -> set[str]:
    """Texts that tell a pattern from another: what it says with nothing where any run of
    characters may stand, with something there, and with something before it and after it."""
    said = pattern.replace("%", "").replace("_", "o")
    apart = pattern.replace("%", "o").replace("_", "o")
    return {x for x in (said, apart, f"o{said}", f"{said}o", f"o{said}o") if x}


def _paired(held: Value, value: Value) -> tuple[Any, Any]:
    a, b = _as_number(held), _as_number(value)
    return (a, b) if a is not None and b is not None else (str(held), str(value))


def _computed[N: (float, _Double)](
    e: FigureFormula, figure: Callable[[int], N | None], written: Callable[[float], N]
) -> N | None:
    """Definition table derive.formula, on the figures of one group."""
    if e.measure is not None:
        return figure(e.measure)
    if e.number is not None:
        return written(e.number)
    assert e.left is not None and e.right is not None
    a, b = _computed(e.left, figure, written), _computed(e.right, figure, written)
    if a is None or b is None:
        return None
    if e.op == "/":
        return a / b if b else None
    return a * b if e.op == "*" else a + b if e.op == "+" else a - b


def _made[N: (float, _Double)](
    d: Derived, at: int, figure: Callable[[int], N | None], written: Callable[[float], N]
) -> N | None:
    """What the measure at `at`, made of those before it, comes to; `figure`: what one of them
    does, `written`: a number of the formula."""
    if not all(0 <= i < at for i in d.reads()):
        raise Uncomputed("order")
    if d.formula is not None:
        return _computed(d.formula, figure, written)
    if d.op not in ("ratio", "sum", "difference") or d.other is None:
        raise Uncomputed(d.op)
    a, b = figure(d.of), figure(d.other)
    if a is None or b is None:
        return None
    if d.op == "ratio":
        return a / b if b else None
    return a + b if d.op == "sum" else a - b


def _spread(aggregation: str, values: Sequence[float]) -> float | None:
    """Definition table agg.spread."""
    among = len(values) - 1 if aggregation.endswith("_samp") else len(values)
    if not among:
        return None
    average = math.fsum(values) / len(values)
    squared = math.fsum((v - average) ** 2 for v in values) / among
    return math.sqrt(squared) if aggregation.startswith("stddev") else squared


def _figure(measures: Sequence[Measure], at: int, rows: _Read) -> float | None:
    m = measures[at]
    if m.derive is not None:
        return _made(m.derive, at, lambda i: _figure(measures, i, rows), float)
    if m.table is None or m.aggregation is None:
        raise Uncomputed("measure")
    kept = [r for r in rows.of(m.table) if all(_holds(f, r) for f in m.filters)]
    if m.aggregation in ("first", "last"):
        if m.by is None or m.column is None or not kept:
            raise Uncomputed(m.aggregation)
        order = sorted(kept, key=lambda r: str(r[m.table or "", m.by or ""]))
        return _as_number(order[0 if m.aggregation == "first" else -1][m.table, m.column])
    if m.aggregation == "count" and m.column is None and m.expression is None and not m.between:
        return float(len(kept))
    if m.aggregation == "count_distinct" and m.column is not None:
        return float(len({r[m.table, m.column] for r in kept} - {None}))
    if m.between is not None:
        values = [_between(m.between, r) for r in kept]
    elif m.expression is not None:
        values = [_number(m.expression, r) for r in kept]
    elif m.column is not None:
        values = [_as_number(r[m.table, m.column]) for r in kept]
    else:
        raise Uncomputed(m.aggregation)
    held = [v for v in values if v is not None]
    if m.when_missing is not None and len(held) < len(kept):
        return None
    whole = len(kept) if m.denominator_scope == "all_rows" else len(held)
    if m.aggregation == "count":
        return float(len(held))
    if not held:
        return None
    if m.aggregation == "avg":
        return math.fsum(held) / whole
    if m.aggregation == "sum":
        return math.fsum(held)
    if m.aggregation in ("min", "max"):
        return min(held) if m.aggregation == "min" else max(held)
    if m.aggregation in SPREADS:
        return _spread(m.aggregation, held)
    raise Uncomputed(m.aggregation)
