"""The parts of a date as SQL writes them, for the calculations core.query.written_sql reads.

A document says the first of a month, a night from ten until six, a check done in a later month
than it was due. SQL writes these by functions of the date, and a spec by a column of its own for
each part (core.knowledge.date_parts, definition table date.part): `HOUR(calls.rung_at)` is the
column `rung_at.hour_of_day`. So where an expression is parsed each such function of a date's own
column is put in its place as that column (`Parts.placed`), and what stands beside it is read as
the part is told:

- a number: YEAR, QUARTER, MONTH, DAY, DAY_OF_WEEK (Monday 1 to Sunday 7) and HOUR of it, and the
  days left in its month, DATE_DIFF('day', x, LAST_DAY_OF_MONTH(x));
- the month or the year it is of: DATE_TRUNC('month', x), held against another date's or against
  the first day of one, or DATE_FORMAT(x, '%Y-%m');
- the time of day: DATE_FORMAT(x, '%H:%i'), or CAST(x AS TIME).

What a part cannot be is told back with what it is: an hour 24, a day of the week 0, a night
written `>= 22 AND < 6`, which no hour is. What no part says (a week, a minute alone, a part of a
moment moved or chosen) is left as it is written, and refused as any other function is.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Literal

from sqlglot import exp

from core.knowledge.date_parts import (
    PARTS,
    DatePart,
    PartColumn,
    part_column,
    part_of,
    says_zone,
)
from core.knowledge.days import day_of
from core.knowledge.model import TableKnowledge
from core.query.document_dates import OfDate
from core.query.document_days import days_of
from core.query.plan.expression import exact, value_kind
from core.query.spec import (
    CalendarPeriod,
    ColumnRef,
    ColumnsCompared,
    CompareOp,
    Condition,
    ConditionTree,
    Mapped,
)
from core.query.written_sql import (
    _FLIPPED,
    _HOLDS,
    _OF_A_MONTH,
    _PLACE,
    NotComputed,
    NotRead,
    Reader,
    Rows,
    _a_value,
    _all,
    _any,
    _condition,
    _open,
    _to_day,
    _uncast,
    _unit,
    told_as,
)

# The functions of a date that are a number of it, and what EXTRACT calls them.
_NUMBERS: dict[type[exp.Expr], str] = {
    exp.Year: "year",
    exp.Quarter: "quarter_of_year",
    exp.Month: "month_of_year",
    exp.Day: "day_of_month",
    exp.DayOfMonth: "day_of_month",
    exp.DayOfWeekIso: "day_of_week",
    exp.Hour: "hour_of_day",
}
_EXTRACTED = {
    "YEAR": "year",
    "QUARTER": "quarter_of_year",
    "MONTH": "month_of_year",
    "DAY": "day_of_month",
    "DAY_OF_MONTH": "day_of_month",
    "DOW": "day_of_week",
    "DAY_OF_WEEK": "day_of_week",
    "HOUR": "hour_of_day",
}
# What a date cut to the first instant of a unit is told by, and the unit it is the first of.
_CUT = {"MONTH": "year_month", "QUARTER": "quarter_of_year", "YEAR": "year"}
_FIRST_OF: dict[str, CalendarPeriod] = {
    "year_month": "month",
    "quarter_of_year": "quarter",
    "year": "year",
}
# What a text made of a date tells, by the letters of its form, the longest unit first.
_TEXTS = {
    "Y": "year",
    "Ym": "year_month",
    "Ymd": "date",
    "m": "month_of_year",
    "d": "day_of_month",
    "H": "hour_of_day",
    "HM": "time_of_day",
    "HMS": "time_of_day",
}
# The form of a part that is a text, and FORMAT_DATETIME's letters as DATE_FORMAT's.
_OWN_FORM = {"date": "%Y-%m-%d", "year_month": "%Y-%m", "time_of_day": "%H:%M"}
_LETTERS = {"yyyy": "%Y", "MM": "%m", "dd": "%d", "HH": "%H", "mm": "%M", "ss": "%S"}
_CLOCK = re.compile(r"(\d{1,2}):(\d{2})(?::(\d{2})(?:\.0+)?)?")

_WEEKDAYS = "the day of the week is DAY_OF_WEEK(x), 1 for Monday to 7 for Sunday"
_MINUTES = "a time of day to its minute is DATE_FORMAT(x, '%H:%i') >= '09:30'"
_OVER_THE_END = (
    "what runs over midnight, or over the end of a week or a year, is one or the other: "
    "HOUR(x) >= 22 OR HOUR(x) < 6"
)

type _Way = Literal["number", "first", "text", "clock"]


@dataclass(frozen=True)
class Written:
    """A part of a date as SQL wrote it: the date's own column, which part, and how. A `number`;
    the `first` instant of the month, the quarter or the year it is of; a `text`, in its `form`;
    the `clock`, a time of day to the second. `said`: the SQL itself."""

    of: ColumnRef
    part: DatePart
    way: _Way
    form: str = ""
    said: str = ""

    def by(self, part: str) -> ColumnRef:
        """A part of the date as a spec names it."""
        return ColumnRef(table=self.of.table, column=f"{self.of.column}.{part}", via=self.of.via)

    def quarter(self) -> bool:
        """The first instant of a quarter: a quarter with its year, which is two parts."""
        return self.way == "first" and self.part.name == "quarter_of_year"


@dataclass
class Parts:
    """The parts of dates in what a Reader reads: each by its place there, and by table and name
    the columns a spec has for them, and the date each is of."""

    reader: Reader
    columns: dict[tuple[str, str], PartColumn] = field(default_factory=dict)
    dates: dict[tuple[str, str], OfDate] = field(default_factory=dict)
    _written: dict[int, Written] = field(default_factory=dict)
    _said: dict[tuple[str, str], str] = field(default_factory=dict)

    # ---- what is written -------------------------------------------------------------

    def placed(self, tree: exp.Expr) -> exp.Expr:
        """`tree` with each part of a date's own column in its place, as a column."""

        def one(e: exp.Expr) -> exp.Expr:
            if (written := self._read(e)) is None:
                return e
            paths, said = self.reader._paths, self.reader._named(e.sql(dialect="trino"))
            self._written[len(paths)] = replace(written, said=said)
            paths.append(said)
            return exp.column(f"{_PLACE}{len(paths) - 1}", quoted=True)

        return tree.transform(one)

    def at(self, e: exp.Expr) -> Written | None:
        """The part of a date `e` is."""
        name = str(e.name) if isinstance(e := _open(e), exp.Column) else ""
        return self._written.get(int(name[1:])) if name.startswith(_PLACE) else None

    def column(self, e: exp.Expr) -> ColumnRef | None:
        """The column a spec has for the part of a date `e` is, where its values are told apart by
        that; None: `e` is no part of a date."""
        if (w := self.at(e)) is None:
            return None
        if w.quarter() or w.way == "clock":
            raise NotComputed(self.reader._written(e))
        return self._by(w)

    def holds(self, of: ColumnRef | Mapped | Condition) -> bool:
        """Whether a column is a part of a date."""
        return (of.table, of.column) in self.columns

    def is_number(self, e: exp.Expr) -> bool:
        """Whether a part is a number: the text of one counts as it, a month's first day not."""
        w = self.at(_uncast(e))
        return w is not None and w.part.number and w.way != "first"

    def day(self, column: ColumnRef) -> ColumnRef | None:
        """The days of a time's column as a column; None: a spec has none for it."""
        if part_of(self._table(column), f"{column.column}.date") is None:
            return None
        return self._by(Written(column, PARTS["date"], "text"))

    def _by(self, w: Written, part: str = "") -> ColumnRef:
        found = w.by(part or w.part.name)
        key = found.table, found.column
        of, kind = self.reader.known(w.of), part or w.part.name
        self.columns[key] = part_column(of, PARTS[kind])
        self.dates[key] = OfDate(found.table, of.name, kind, f"{self._table(found).name}.{of.name}")
        self._said.setdefault(key, w.said)
        return found

    def _table(self, column: ColumnRef) -> TableKnowledge:
        return next(t for t in self.reader.view.tables if t.id == column.table)

    def _read(self, e: exp.Expr) -> Written | None:
        """The part of a date's own column `e` is; None: something else."""
        if (name := _NUMBERS.get(type(e))) is not None:
            return self._part(e, e.this, name, "number")
        if isinstance(e, exp.Extract):
            unit = str(e.this.name).upper()
            if (name := _EXTRACTED.get(unit)) is not None:
                return self._part(e, e.expression, name, "number")
            return self._told_back(e, e.expression, _MINUTES) if unit == "MINUTE" else None
        if isinstance(e, exp.Minute):
            return self._told_back(e, e.this, _MINUTES)
        if isinstance(e, exp.DayOfWeek):  # DAYOFWEEK, whose week begins on Sunday elsewhere
            return self._told_back(e, e.this, _WEEKDAYS)
        if isinstance(e, exp.TimestampTrunc | exp.DateTrunc):
            name = _CUT.get(_unit(e.args.get("unit")))
            return self._part(e, e.this, name, "first") if name is not None else None
        if isinstance(e, exp.Cast) and e.to.this == exp.DataType.Type.TIME:
            return self._part(e, e.this, "time_of_day", "clock")
        if isinstance(e, exp.DateDiff) and isinstance(last := _open(e.this), exp.LastDay):
            its_own = self._date(e.expression), self._date(last.this)
            same = its_own[0] and its_own[1] and its_own[0][0] == its_own[1][0]
            if not same or _unit(e.args.get("unit")) != "DAY":
                return None
            return self._part(e, e.expression, "days_left_in_month", "number")
        if (told := _as_text(e)) is None:
            return None
        of, form = told
        letters = "".join(re.findall("%(.)", form))
        if letters in ("A", "a", "w", "u"):
            return self._told_back(e, of, _WEEKDAYS)
        name = _TEXTS.get(letters)
        if name is None or (PARTS[name].number and form != f"%{letters}"):
            return None
        return self._part(e, of, name, "clock" if letters == "HMS" else "text", form)

    def _told_back(self, e: exp.Expr, of: exp.Expr, told: str) -> None:
        """Tells how what `e` writes of a date's own column is written."""
        if self._date(of) is not None:
            raise NotRead(f"{self.reader._written(e)} is not read: {told}")

    def _part(
        self, e: exp.Expr, of: exp.Expr, name: str, way: _Way, form: str = ""
    ) -> Written | None:
        """The part `name` of the date `of`, where that is a column's own; `e` writes it."""
        if (found := self._date(of)) is None:
            return None
        (column, by_day), part = found, PARTS[name]
        table, told = self._table(column), told_as(self.reader.view, column.table, column.column)
        if part.of_time and told is not None and (by_day or told == "day"):
            raise NotRead(
                f"{self.reader._written(e)}: a day has no time of day. It is of a column that "
                "holds a time, as it is; where none does, it goes to `missing`"
            )
        zoned = part.of_time and says_zone(table, self.reader.known(column))
        if zoned or part_of(table, f"{column.column}.{name}") is None:
            raise NotComputed(self.reader._written(e))
        return Written(column, part, way, form)

    def _date(self, e: exp.Expr) -> tuple[ColumnRef, bool] | None:
        """The column whose date `e` is, and whether by its day alone (DATE(x)); None: it is no
        column's own (a moment moved, or one of several)."""
        e, by_day = _open(e), False
        while (day := _to_day(e)) is not None or _as_a_time(e):
            e, by_day = _open(day or e.this), by_day or day is not None
        if self.reader._path(e) is None or self.at(e) is not None:
            return None
        column = self.reader._column(e)
        return (column, by_day) if column is not None else None

    # ---- what stands beside it ---------------------------------------------------------

    def compared(self, left: exp.Expr, op: CompareOp, right: exp.Expr) -> Rows | None:
        """A part of a date held against a value, the same part of another date, or a column that
        holds such texts. None: neither side is one, or it is a number, compared as numbers are."""
        one, other = self.at(_uncast(left)), self.at(_uncast(right))
        if one is None and other is None:
            return self._last_day(left, op, right)
        whole = f"{self.reader._written(left)} {op} {self.reader._written(right)}"
        if one is not None and other is not None:
            return self._two(one, op, other, whole)
        if one is None:
            one, op, right = other, _FLIPPED[op], left
        assert one is not None
        if _a_value(right) and not one.quarter():
            held, value = self._value(one, op, right, whole)
            return _condition(self._by(one), held, value)
        if one.way == "number":
            return None
        if one.way == "first" and (found := self._date(right)) is not None and found[0] == one.of:
            return self._its_first_day(one, op, found[1], whole)
        if one.way == "first":
            its = self.reader._times.in_its(one.of, _FIRST_OF[one.part.name], op, right)
            if its is not None:
                return its
        column = self.reader._column(right) if one.form == _OWN_FORM.get(one.part.name) else None
        if column is None or value_kind(self.reader.known(column).type) != "text":
            raise NotComputed(whole)
        return ConditionTree(columns=ColumnsCompared(column=self._by(one), op=op, other=column))

    def among(self, of: exp.Expr, values: Sequence[exp.Expr], op: str) -> Rows | None:
        """A part of a date IN several; None: `of` is none."""
        if (one := self.at(_uncast(of))) is None:
            return None
        if one.quarter() or not all(map(_a_value, values)):
            each = [self.reader._compared(of, "=", v) for v in values]
            return _any(each) if op == "in" else ConditionTree(none_of=each)
        whole = f"{self.reader._written(of)} IN"
        told = (f"{whole} {self.reader._written(v)}" for v in values)
        found = [self._value(one, "=", v, said)[1] for v, said in zip(values, told, strict=True)]
        found = list(dict.fromkeys(found))
        if len(found) == 1:
            return _condition(self._by(one), "=" if op == "in" else "!=", found[0])
        return _condition(self._by(one), op, found)

    def between(self, of: exp.Expr, low: exp.Expr, high: exp.Expr) -> Rows | None:
        """A part of a date BETWEEN two values; None: `of` is none, or no values stand there."""
        one = self.at(_uncast(of))
        if one is None or one.quarter() or not (_a_value(low) and _a_value(high)):
            return None
        ends = [self.reader._written(x) for x in (of, low, high)]
        whole = "{} BETWEEN {} AND {}".format(*ends)
        _, a = self._value(one, ">=", low, whole)
        _, b = self._value(one, "<=", high, whole)
        if float(a) > float(b) if one.part.number else a > b:
            raise NotRead(f"{whole} is so of no row: {_OVER_THE_END}")
        return _condition(self._by(one), "between", [a, b])

    def together(self, rows: Sequence[Rows]) -> None:
        """Tells back conditions of one part of a date that hold for none of all it can be."""
        of: dict[tuple[str, str, str], list[Condition]] = {}
        for c in rows:
            if isinstance(c, Condition) and self.holds(c):
                of.setdefault((c.table, c.column, "".join(c.via)), []).append(c)
        for (table, column, _), those in of.items():
            every = _each_of(PARTS[column.rpartition(".")[2]])
            if len(those) > 1 and every and not any(all(_met(c, x) for c in those) for x in every):
                held = " AND ".join(f"{c.op} {c.value}" for c in those)
                raise NotRead(
                    f"{self._said[table, column]} {held} is so of no row: {_OVER_THE_END}"
                )

    # ---- pieces ------------------------------------------------------------------------

    def _two(self, one: Written, op: CompareOp, other: Written, whole: str) -> Rows:
        """One part of two dates."""
        if (one.part, one.way, one.form) != (other.part, other.way, other.form):
            raise NotRead(f"{whole} holds two things against each other that are not of one kind")
        if one.of == other.of:
            raise NotRead(f"{whole} holds a date against itself")
        if one.way == "clock" or (one.quarter() and op not in ("=", "!=")):
            raise NotComputed(whole)

        def held(part: str, op: CompareOp) -> ConditionTree:
            columns = [self._by(w, part) for w in (one, other)]
            compared = ColumnsCompared(column=columns[0], op=op, other=columns[1])
            return ConditionTree(columns=compared)

        if not one.quarter():
            return held(one.part.name, op)
        both = [held("year", op), held("quarter_of_year", op)]
        return _all(both) if op == "=" else _any(both)

    def _value(self, w: Written, op: CompareOp, e: exp.Expr, whole: str) -> tuple[CompareOp, str]:
        """What is written beside a part of a date as that part is told, and how it is held
        against it."""
        e = _uncast(e)
        text = str(e.this).strip() if isinstance(e, exp.Literal) and e.is_string else ""
        if w.part.name == "time_of_day":
            return self._time(w, op, text, whole)
        if w.way == "first":
            return op, _whose_first(w.part, text, whole)
        if not w.part.number:
            try:
                return op, datetime.strptime(text, w.form).strftime(_OWN_FORM[w.part.name])
            except ValueError:
                raise NotRead(f"{whole}: {text or 'that'} is not written so") from None
        number = float(text) if re.fullmatch(r"\d+", text) else self.reader._literal(_open(e))
        if number is not None:
            self.reader.numbers.add(exact(number))
        if number == w.part.most + 1 and op == "<":
            # "Until 24": any hour there is, and not where there is none.
            op, number = "<=", w.part.most
        if number is None or not w.part.holds(f"{number:g}"):
            raise NotRead(f"{whole}: {_can_be(w.part)}")
        return op, f"{exact(number):f}"

    def _time(self, w: Written, op: CompareOp, text: str, whole: str) -> tuple[CompareOp, str]:
        """A time of day held against one written out, both by their minutes. A row's own is held
        to the second where it is written so: at 06:00:30 it is past 6:00, and of that minute."""
        if w.way == "text":
            text = text if text == "24:00" else _as_a_clock(text, w.form)
        found = _CLOCK.fullmatch(text)
        hour, minute, second = (int(n or 0) for n in found.groups()) if found else (99, 0, 0)
        if (hour, minute, second, op) == (24, 0, 0, "<"):
            return "<=", "23:59"
        if hour > 23 or minute > 59 or second > 59:
            raise NotRead(f"{whole}: {_MINUTES}")
        at = f"{hour:02d}:{minute:02d}"
        by_the_minute = (0, ">="), (0, "<"), (59, ">"), (59, "<=")
        if w.way == "clock" and (second, op) not in by_the_minute:
            raise NotRead(
                f"{whole} is to the second; to its minute, DATE_FORMAT(x, '%H:%i') {op} '{at}'"
            )
        return op, at

    def _its_first_day(self, w: Written, op: CompareOp, by_day: bool, whole: str) -> Rows:
        """DATE(x) = DATE_TRUNC('month', x): the first day of a month."""
        self._a_day(w.of, by_day, whole)
        if op not in ("=", "!="):
            raise NotRead(f"{whole} is so of every row with a date, or of none")
        names = {"year_month": ["day_of_month"], "year": ["day_of_month", "month_of_year"]}
        if (of := names.get(w.part.name)) is None:
            raise NotComputed(whole)
        first = [_condition(self._by(w, name), op, "1") for name in of]
        return _all(first) if op == "=" else _any(first)

    def _last_day(self, left: exp.Expr, op: CompareOp, right: exp.Expr) -> Rows | None:
        """DATE(x) = LAST_DAY_OF_MONTH(x): no day of its month is left."""
        for last, other in ((_uncast(left), right), (_uncast(right), left)):
            if not isinstance(last, exp.LastDay) or op not in ("=", "!="):
                continue
            of, held = self._date(last.this), self._date(other)
            if of is None or held is None or of[0] != held[0]:
                continue
            whole = f"{self.reader._written(left)} {op} {self.reader._written(right)}"
            self._a_day(of[0], held[1], whole)
            if _of_each_day(self._table(of[0]), of[0].column):
                raise NotRead(f"{whole}: a row is the record of one day. {_OF_A_MONTH}")
            w = Written(of[0], PARTS["days_left_in_month"], "number")
            return _condition(self._by(w), op, "0")
        return None

    def _a_day(self, of: ColumnRef, by_day: bool, whole: str) -> None:
        if not by_day and told_as(self.reader.view, of.table, of.column) != "day":
            raise NotRead(f"{whole}: a time is held against a day. Write DATE(x) of the time")


def _of_each_day(table: TableKnowledge, column: str) -> bool:
    """Whether a row of a table is the record of one day, of a thing or of all: the last one of a
    month stands for it then, whichever day that is."""
    return column in days_of(table) or (table.key_verified and column in table.key_columns)


def _as_a_time(e: exp.Expr) -> bool:
    """A value taken as the time it is: CAST(x AS TIMESTAMP), or a text by its form."""
    cast = isinstance(e, exp.Cast) and e.to.this in exp.DataType.TEMPORAL_TYPES
    return cast or isinstance(e, exp.StrToTime | exp.FromISO8601Timestamp)


def _as_text(e: exp.Expr) -> tuple[exp.Expr, str] | None:
    """What is written as a text, and in what form: DATE_FORMAT(x, '%Y-%m')."""
    if isinstance(e, exp.TimeToStr):
        of, form = e.this, e.args.get("format")
    elif isinstance(e, exp.Anonymous) and str(e.this).upper() == "FORMAT_DATETIME":
        of, form = (*e.expressions, None, None)[:2]
    else:
        return None
    if of is None or not isinstance(form, exp.Literal):
        return None
    said = str(form.this)
    if isinstance(e, exp.Anonymous):  # its letters: EEEE, the day of the week by its name
        said = re.sub(r"([A-Za-z])\1*", lambda m: _LETTERS.get(m[0], f"%{m[1]}"), said)
        said = said.replace("%E", "%A")
    return of, said


def _as_a_clock(text: str, form: str) -> str:
    try:
        return f"{datetime.strptime(text, form):%H:%M}"
    except ValueError:
        return ""


def _whose_first(part: DatePart, text: str, whole: str) -> str:
    """The month or the year whose first day is written."""
    if part.name == "year_month" and part.holds(text):
        return text
    day, unit = day_of(text), "year" if part.name == "year" else "month"
    if day is None or day.day != 1 or (unit == "year" and day.month != 1):
        raise NotRead(f"{whole}: DATE_TRUNC('{unit}', x) is the first day of a {unit}")
    return str(day.year) if unit == "year" else f"{day.year:04d}-{day.month:02d}"


def _can_be(part: DatePart) -> str:
    if part.name == "day_of_week":
        return _WEEKDAYS
    told = f"it is a whole number from {part.least} to {part.most}"
    return f"{told}, and {_MINUTES}" if part.of_time else told


def _each_of(part: DatePart) -> Sequence[Any]:
    """All that a part can be; none of a year, or of a day of one."""
    if part.name == "time_of_day":
        return [f"{n // 60:02d}:{n % 60:02d}" for n in range(24 * 60)]
    return range(part.least, part.most + 1) if part.number and part.name != "year" else []


def _met(c: Condition, x: Any) -> bool:
    """Whether what a part can be meets a condition on it."""
    if c.op in ("is null", "is not null"):
        return True
    written: Iterable[str] = [c.value] if isinstance(c.value, str) else c.value
    held = [v if isinstance(x, str) else float(v) for v in written]
    if c.op == "between":
        return bool(held[0] <= x <= held[1])
    if c.op in ("in", "not in"):
        return (x in held) == (c.op == "in")
    return next(meets for op, meets in _HOLDS.items() if op == c.op)(x, held[0])
