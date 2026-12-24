"""The periods a question states that a spec, saying them by its conditions, holds for no figure:
sent back once, as a condition the question states by a number and the spec holds nowhere is
(condition_coverage), and read so again, not answered here (period.unstated). And the days each
figure is of where they are its own (said), told with the answer.

A spec writes the question's one period as its own (QuerySpec.period, period_relative): every
figure's, its days checked where they are read (relative_days). Where the figures' periods differ
("March and April sign-ups") each says its own by conditions on a date, and nothing looked for the
period in them: a figure no date keeps counts every day there is, and one kept by another date
than the one asked (the sign-ups of March, by birthdays before 1993) reads as the month's
(2026-12-24, four shapes answered with other rows' counts).

Which words state a period is the writer's to list (QuerySpec.stated, kind period); each is checked
to be the question's. One that writes numbers ("2026년 3월", "last 30 days") is held by days said by
one of those numbers, or by as long a time; one that writes none ("지난달", "recently") by any date.
No word is read here as a month, a length or a side of a day: what is found is that nothing in the
spec can be the period, never that something is: "March" and "until March" are one to it, and the
answer says which days it counted. A figure beside others that no date keeps may be asked over all
of time ("and all members"): it is answered, said to be of every date, unless its own name says a
period its dates do not hold ("March sales").

The days are read however a table keeps them: a date, a year or a month written as one value
(202603, 2026/03), a year and its months each a number in a column of its own, a year among other
letters (FY2025, 2026Q3). And however a period is said: "2023, 2024 and 2025" is one time from the
first of them to the last, and the last 5 years may begin with a January (the review of
2026-12-25: right specs, sent back and then left to a later path).
"""

import calendar
import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from pydantic import BaseModel

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot
from core.query.counted_days import asked_day, counted, counted_by, day_written
from core.query.notes import Note, note
from core.query.plan.periods import said_in
from core.query.spec import (
    Condition,
    Dimension,
    During,
    Measure,
    Period,
    QuerySpec,
    RowsIn,
    Window,
)

_NUMBER = re.compile(r"\d+")
# Conditions that keep the rows of some values (not those that leave some out).
_FROM = frozenset({"=", "in", "like", "between", ">", ">="})
_TO = frozenset({"=", "in", "like", "between", "<", "<="})
_DAY = timedelta(days=1)
# The most quarters a length of time is read as (three years of them).
_QUARTERS = 12
# A year or a month a condition writes with no day of it: "2026", "2026-03", "2026/03", "202603".
_YEAR = re.compile(r"(?:19|20|21)\d\d")
_MONTH = re.compile(r"((?:19|20|21)\d\d)[-/.]?(0[1-9]|1[0-2])")
# A year among other letters: "FY2025", "2026Q3".
_YEAR_WITHIN = re.compile(r"(?<!\d)(?:19|20|21)\d\d(?!\d)")
# The month of a year, a number of its own ("3", "03"); the hour and minute written after a day.
_MONTH_NUMBER = re.compile(r"0?[1-9]|1[0-2]")
_CLOCK = re.compile(r"[ T]([01]\d|2[0-3]):([0-5]\d)")
# What a day is in: its place among the years, the quarters, the months or the days there are, the
# numbers one of them is said by, and how many there are before a number is said again.
_UNITS: tuple[tuple[Callable[[date], int], Callable[[int], set[int]], int], ...] = (
    (lambda d: d.year, lambda n: {n, n % 100}, 100),
    (lambda d: d.year * 4 + (d.month - 1) // 3, lambda n: {n % 4 + 1}, 4),
    (lambda d: d.year * 12 + d.month - 1, lambda n: {n % 12 + 1}, 12),
    (lambda d: d.toordinal(), lambda n: {date.fromordinal(n).day}, 31),
)


@dataclass(frozen=True)
class Unheld:
    """The periods of the question that the dates of no figure hold, and the figures named by one
    that their own dates do not."""

    periods: tuple[str, ...] = ()
    figures: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.periods or self.figures)


@dataclass
class _Dates:
    """What dates keep a figure's rows by: whether any does, the numbers its days are said by, the
    times they are of (the first and the last day, or the one an open end is said by), those that
    run till now (`since`, their first days), and the days themselves; and the words that keep
    them by a value of no number ("March")."""

    dated: bool = False
    numbers: set[int] = field(default_factory=set)
    spans: list[tuple[date, date]] = field(default_factory=list)
    ends: set[date] = field(default_factory=set)
    since: set[date] = field(default_factory=set)
    days: set[date] = field(default_factory=set)
    words: set[str] = field(default_factory=set)

    def hold(self, quote: str, beside: AbstractSet[int] = frozenset()) -> bool:
        """Whether these can be the period `quote` says, `beside` the numbers of the question's
        others: by its year and by the rest of it, each by one of its numbers. A value of no
        number may be the rest ("March" for "2026년 3월"), so it is not looked for beside one."""
        said = _numbers_in(quote)
        if not said:
            return self.dated or any(_says(quote, word) for word in self.words)
        years = {n for n in said if _YEAR.fullmatch(str(n))}
        rest = said - years
        if not years or not rest or self.words:
            return self._said_by(said, beside)
        # The first and the last day of whole years are said by the years, and by their own dates
        # once the year is said ("2026년 1월 1일부터 12월 31일까지").
        times = [*self.spans, *((day,) for day in self.ends)]
        return self._said_by(years, beside) and (
            self._said_by(rest, beside)
            or any(all(_written_by(day) & rest for day in time) for time in times)
        )

    def _said_by(self, said: set[int], beside: AbstractSet[int]) -> bool:
        # So many quarters are three times as many months. A length of time is held from a day to
        # the day asked too.
        lengths = said | {3 * n for n in said if n <= _QUARTERS}
        now = asked_day()
        till_now = [(first, now) for first in self.since if now is not None]
        return (
            bool(said & self.numbers)
            or any(counted(first, last, n) for first, last in self.spans for n in lengths)
            or any(counted_by(n, self.days) for n in lengths)
            or any(_begun(first, last, n) for first, last in till_now for n in lengths)
            or any(_among(said, beside | said, *time) for time in [*self.spans, *till_now])
        )


def periods_said(question: str | None, spec: QuerySpec) -> list[str]:
    """The words the writer listed as a period of the question's, in them (said_in)."""
    return [s.quote for s in spec.stated if s.kind == "period" and said_in(s.quote, question)]


def unheld(snapshot: KnowledgeSnapshot, question: str | None, spec: QuerySpec) -> Unheld:
    """The periods of the question the spec's dates do not hold. None of one whose period is every
    figure's (relative_days checks it), of one that answers nothing, and of one that lists no
    period of the question."""
    asked = periods_said(question, spec)
    if not asked or not _each_its_own(spec):
        return Unheld()
    whole, kept = _figures(snapshot, spec)
    numbers = {n for quote in asked for n in _numbers_in(quote)}
    measures = (spec.over or spec).measures

    def held(place: int, quote: str, seen: frozenset[int] = frozenset()) -> bool:
        """Whether a figure's own dates hold a period, or those of one it is made of."""
        if place in kept:
            return whole.hold(quote) or kept[place].hold(quote)
        derive = measures[place].derive if 0 <= place < len(measures) else None
        read = {derive.of, derive.other} - {None} - seen if derive is not None else set()
        return derive is None or any(held(n, quote, seen | {place}) for n in read if n is not None)

    return Unheld(
        tuple(q for q in asked if not any(d.hold(q, numbers) for d in (whole, *kept.values()))),
        tuple(
            figure.label
            for place, figure in enumerate(measures)
            if any(_names(figure.label, q) and not held(place, q) for q in asked)
        ),
    )


def rates_apart(
    snapshot: KnowledgeSnapshot, question: str | None, spec: QuerySpec
) -> dict[str, str]:
    """The rates of a period's rows and rows no date keeps, each with the period, that are no share
    a figure has in all of its own: "the share of grade G in March's sign-ups", the month left out
    below, and "March's grade G sign-ups in all members" are written as the same two figures. Which
    was asked is the writer's to say again (rate_repair), told once."""
    asked = periods_said(question, spec)
    if not asked or not _each_its_own(spec):
        return {}
    whole, kept = _figures(snapshot, spec)
    columns = _columns(snapshot)
    measures = (spec.over or spec).measures
    found: dict[str, str] = {}
    for m in measures:
        if m.derive is None or m.derive.op != "ratio" or m.derive.other is None:
            continue
        ends = m.derive.of, m.derive.other
        if whole.dated or not all(end in kept for end in ends):
            continue
        for of, beside in (ends, ends[::-1]):
            undated = not kept[beside].dated
            said = [q for q in asked if undated and kept[of].hold(q) and not kept[beside].hold(q)]
            if said and not _all_of(columns, measures[of], measures[beside]):
                found[m.label] = said[0]
    return found


def _all_of(columns: dict[tuple[str, str], ColumnKnowledge], part: Measure, whole: Measure) -> bool:
    """Whether one figure is another's on some days: the same but for conditions on a date."""

    def counted_as(measure: Measure) -> dict[str, Any]:
        return measure.model_dump(exclude={"label", "filters", "decimals"})

    def undated(measure: Measure) -> list[Any]:
        return [
            c
            for c in measure.filters
            if not (isinstance(c, Condition) and _dated(columns.get((c.table, c.column))))
        ]

    beside, within = undated(whole), undated(part)
    alike = all(c in beside for c in within) and all(c in within for c in beside)
    return alike and counted_as(part) == counted_as(whole)


def said(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Note]:
    """The days each figure is of, where the question's periods are the figures' own: those its
    conditions keep of each date, and that a figure beside them is of every date there is."""
    if not periods_said(None, spec) or not _each_its_own(spec):
        return []
    whole, kept = _figures(snapshot, spec)
    measures = (spec.over or spec).measures
    of_days: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    for place in kept:
        for days in _own_days(snapshot, spec, measures[place]):
            of_days[days].append(measures[place].label)
    # One kept by the month's number in a column of its own is of no date, and of the period.
    numbers = {n for quote in periods_said(None, spec) for n in _numbers_in(quote)}
    of_all = [
        measures[place].label
        for place, dates in kept.items()
        if not (dates.dated or whole.dated or dates.numbers & numbers)
    ]
    return [
        *(
            note("sense.dated_by", measure=", ".join(labels), column=column, days=_said(*days))
            for (column, *days), labels in of_days.items()
        ),
        *([note("sense.undated", measure=", ".join(of_all))] if of_days and of_all else []),
    ]


def repair(found: Unheld) -> str:
    """What the model is told of the periods its dates do not hold."""
    words = [f"'{q}'" for q in found.periods or found.figures]
    where = "질문이 말한 기간이" if found.periods else "이름에 기간이 있는 다음 측정에 그 기간이"
    return (
        f"{where} 계산에 없습니다: {', '.join(words)}. 그 기간으로 거르는 조건이 없으면, 모든 "
        "측정이 한 기간일 때는 period나 period_relative에 적고, 측정마다 다르면 그 측정의 "
        "filters에 그 기간의 날짜 컬럼을 시작과 끝으로 적으세요. 끝만 말한 기간(3월까지)이면 그 "
        "마지막 날을 <=로 적습니다. 그 기간의 행만 남기는 조건이 이미 있으면 period를 더하지 "
        "말고 그대로 두세요."
    )


def rate_repair(rates: dict[str, str]) -> str:
    """What the model is told of the rates of a period's rows and of every date's."""
    each = ", ".join(f"'{label}'({quote})" for label, quote in rates.items())
    return (
        f"다음 비율은 두 수 가운데 하나에만 그 기간이 있고 나머지는 모든 날짜의 행입니다: {each}. "
        "그 기간의 것 가운데의 비율이면(3월 가입자 중 G등급) 두 수의 filters에 모두 그 기간을 "
        "적고, 전체 가운데의 비율이면(전체 회원 중 3월에 가입한 G등급) 그대로 두세요."
    )


def _each_its_own(spec: QuerySpec) -> bool:
    """Whether the periods of a spec, if it has any, are its figures' own: none is said of all."""
    of_all = spec.period or spec.period_relative or (spec.over is not None and spec.over.period)
    return spec.answerable and not spec.parts and not of_all


def _figures(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> tuple[_Dates, dict[int, _Dates]]:
    """The dates that keep every row a spec counts, and those of each of its figures counted from
    rows, by its place (of one counted again over groups, of the figures within)."""
    inner = spec.over
    shared: list[Any] = [value for name, value in spec if name not in ("measures", "over")]
    if inner is not None:
        # What the outer question keeps of the rows counted within it, and its other parts.
        shared += [spec.measures, *(value for name, value in inner if name != "measures")]
    columns = _columns(snapshot)
    whole = _dates(snapshot, columns, shared, spec.used_terms, None)
    whole.dated = whole.dated or _in_time(spec)
    return whole, {
        place: _dates(snapshot, columns, [*shared, m], m.used_terms, m)
        for place, m in enumerate((inner or spec).measures)
        if m.derive is None
    }


def _columns(snapshot: KnowledgeSnapshot) -> dict[tuple[str, str], ColumnKnowledge]:
    return {(t.id, c.name): c for t in snapshot.tables for c in t.columns}


def _own_days(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, figure: Measure
) -> list[tuple[str, str, str]]:
    """The label of each date a figure's own conditions and its question's keep days of, with the
    first and the last of them, and the hour where one is written ("" where nothing bounds it): of
    dates of its own rows, each bounded by one value at a time."""
    columns = _columns(snapshot)
    ends: dict[tuple[str, str], _Ends] = defaultdict(_Ends)
    listed: set[tuple[str, str]] = set()
    whose = spec.over or spec
    for condition in _of_metric(snapshot, figure) + [
        c for c in (*whose.filters, *figure.filters) if isinstance(c, Condition) and not c.via
    ]:
        place = condition.table, condition.column
        if not _dated(columns.get(place)):
            continue
        if condition.op == "in" and len(condition.value) > 1:
            listed.add(place)
        _keep(ends, condition, columns.get(place))
    return [
        (
            columns[place].label or columns[place].name,
            _at(max(kept.first, default=None), kept.starts, "00:00" if kept.stops else ""),
            _at(min(kept.last, default=None), kept.stops, "24:00" if kept.starts else ""),
        )
        for place, kept in ends.items()
        if place not in listed
    ]


def _at(day: date | None, hours: dict[date, str], otherwise: str) -> str:
    """A day as it is said, with the hour its condition writes (`otherwise` where none does)."""
    return f"{day} {hours.get(day, otherwise)}".strip() if day is not None else ""


def _said(first: str, last: str) -> Note:
    """Days by their ends, both counted."""
    if not first:
        return note("days.to", end=last)
    if not last:
        return note("days.from", start=first)
    return note("days.range", start=first, end=last)


def _names(text: str, words: str) -> bool:
    """Whether a text says some words, their spacing and case aside, and no number of them as a
    part of another ("2월" is not in "12월 가입자")."""
    letters = "".join(words.split())
    if not letters:
        return False
    said = r"\s*".join(map(re.escape, letters))
    before = r"(?<!\d)" if letters[0].isdigit() else ""
    after = r"(?!\d)" if letters[-1].isdigit() else ""
    return re.search(f"{before}{said}{after}", text, re.IGNORECASE) is not None


def _says(text: str, word: str) -> bool:
    """Whether a text says a stored value: as a word of its own, in a script that parts them."""
    return re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.IGNORECASE) is not None or (
        not word.isascii() and len(word) > 1 and word in text
    )


def _in_time(spec: QuerySpec) -> bool:
    """Whether the spec reads its rows in time some other way than by keeping dates: as they are
    now or till then ("현재", "to date"), a figure for each month, the row of the latest day, the
    time since the row before."""
    inner = spec.over
    measures = [*spec.measures, *(inner.measures if inner is not None else ())]
    dimensions = [*spec.dimensions, *(inner.dimensions if inner is not None else ())]
    return (
        spec.time_sense in ("day_state", "to_date")
        or any(d.time_grain is not None for d in dimensions)
        or any(m.by or m.gap or m.between or m.period_shift for m in measures)
        or spec.newest_period_first
        or spec.funnel is not None
    )


def _within(value: Any) -> Iterator[BaseModel]:
    """Every part of a spec's value, at any depth."""
    if isinstance(value, BaseModel):
        yield value
        for _, child in value:
            yield from _within(child)
    elif isinstance(value, list):
        for child in value:
            yield from _within(child)


def _numbers_in(text: str) -> set[int]:
    return {int(n) for n in _NUMBER.findall(text)}


def _dated(column: ColumnKnowledge | None) -> bool:
    return column is not None and (
        column.role == "time" or column.type.lower().startswith(("date", "timestamp"))
    )


def _amount(column: ColumnKnowledge | None) -> bool:
    """Whether a column holds amounts or ids: no year and no month, whatever they look like."""
    return column is not None and column.role in ("measure", "identifier")


def _values(condition: Condition) -> list[str]:
    return condition.value if isinstance(condition.value, list) else [condition.value]


def _written(value: str, column: ColumnKnowledge | None) -> tuple[date, date] | None:
    """The first and the last day a condition's value writes: a day, a month, or a year (a
    column of amounts or of ids holds neither a year nor a month)."""
    text = value.strip().rstrip("%").rstrip("-")
    if (day := day_written(text)) is not None:
        return day, day
    if _amount(column):
        return None
    if (month := _MONTH.fullmatch(text)) is not None:
        year, number = int(month[1]), int(month[2])
        return date(year, number, 1), date(year, number, calendar.monthrange(year, number)[1])
    if _YEAR.fullmatch(text) is not None:
        return date(int(text), 1, 1), date(int(text), 12, 31)
    return None


def _whole(first: date | None, last: date | None, months: int) -> bool:
    """Whether a time begins and ends with a year, a half, a quarter or a month."""
    starts = [first, last + _DAY if last is not None else None]
    return all(d is None or (d.day == 1 and (d.month - 1) % months == 0) for d in starts)


def _written_by(day: date) -> set[int]:
    """The numbers of a day's date but its year's, and that of its quarter."""
    return {day.month, day.day, (day.month - 1) // 3 + 1}


def _numbers(first: date | None, last: date | None) -> set[int]:
    """The numbers a time from `first` to `last` is said by, one of them without the other: the
    years of its ends; of no whole years, their months, the quarters it is whole ones of, and the
    week it is; of no whole months, their days. A day a quarter begins or ends on is said by the
    quarter too ("at the end of Q2")."""
    days = [d for d in (first, last) if d is not None]
    found = {n for d in days for n in (d.year, d.year % 100)}
    if _whole(first, last, 12):
        return found
    found |= {(d.month - 1) // n + 1 for n in (1, 3) if _whole(first, last, n) for d in days}
    if _whole(first, last, 1):
        return found
    if first is not None and last is not None and (last - first).days == 6:
        found.add(first.isocalendar().week)
    if first is not None and first == last and (_whole(first, None, 3) or _whole(None, last, 3)):
        found |= _written_by(first)
    return found | {n for d in days for n in (d.month, d.day)}


def _begun(first: date, last: date, n: int) -> bool:
    """Whether a time is of days of `n` months or years and begins with one: the last 5 years, from
    the January of four years before."""
    years, months = last.year - first.year, last.month - first.month
    return first.day == 1 and (
        n == 12 * years + months + 1 or (first.month == 1 and n == years + 1)
    )


def _among(said: AbstractSet[int], named: AbstractSet[int], first: date, last: date) -> bool:
    """Whether one of the numbers `said` is a year's, a quarter's, a month's or a day's in a time
    whose first and last one the numbers `named` say: 2024 where 2023 and 2025 are asked too."""
    for of, numbers, most in _UNITS:
        start, end = of(first), of(last)
        if (
            start < end < start + most
            and numbers(start) & named
            and numbers(end) & named
            and any(numbers(n) & said for n in range(start, end + 1))
        ):
            return True
    return False


@dataclass
class _Ends:
    """The first and the last days a column's conditions keep rows of, those of the last that a
    condition says by the day after ("<"), and the hours written for the first and the last."""

    first: set[date] = field(default_factory=set)
    last: set[date] = field(default_factory=set)
    before: set[date] = field(default_factory=set)
    starts: dict[date, str] = field(default_factory=dict)
    stops: dict[date, str] = field(default_factory=dict)


def _dates(
    snapshot: KnowledgeSnapshot,
    columns: dict[tuple[str, str], ColumnKnowledge],
    parts: Iterable[Any],
    terms: Iterable[str],
    figure: Measure | None,
) -> _Dates:
    """What the dates of a figure's own conditions and of the question's keep its rows by; of no
    figure, the rows a question lists."""
    found = _Dates()
    ends: dict[tuple[str, str], _Ends] = defaultdict(_Ends)
    conditions: list[Condition] = []
    for part in (p for given in parts for p in _within(given)):
        if isinstance(part, Condition):
            conditions.append(part)
        elif isinstance(part, Period):
            ends["", ""].first.add(part.start)
            ends["", ""].last.add(part.end)
        elif isinstance(part, Window | During) or (isinstance(part, RowsIn) and part.date):
            # Rows kept by a date of another row: so many days or months from it, or while it lasts.
            found.dated = True
            found.numbers |= {
                abs(days)
                for name in ("start_days", "end_days", "after")
                if (days := getattr(part, name, None)) is not None
            }
        elif isinstance(part, Dimension) and part.bins:
            found.numbers |= {int(edge) for edge in part.bins}
    conditions += _of_metric(snapshot, figure) if figure is not None else []
    conditions = [c for c in conditions if c.op in _FROM | _TO]
    for condition in conditions:
        column = columns.get((condition.table, condition.column))
        found.dated = found.dated or _dated(column)
        for value in _keep(ends, condition, column):
            # A month or a week kept in a column of its own, or so many days in one of days.
            if column is None or column.role != "identifier":
                found.numbers |= _numbers_in(value)
            if not _amount(column) and not _dated(column):
                found.dated = found.dated or _YEAR_WITHIN.search(value) is not None
                if not _numbers_in(value):
                    found.words.add(value)
    for kept in (*ends.values(), *_months_of_years(conditions, columns)):
        found.dated = True
        _count(found, kept)
    # A word of the project's ("active within 30 days"), and the name of what a figure reads
    # ("sales of 2025", a table or a column for each year): the period may be in what it means.
    named = {t.casefold() for t in terms}
    for term in snapshot.terms:
        if term.term.casefold() in named:
            found.dated = found.dated or _names_a_date(term, columns)
            found.numbers |= _numbers_in(term.model_dump_json(include={"meaning", "structure"}))
    if figure is not None:
        # A part's column is its name, or a reference to one that is a part of its own.
        read = [(getattr(p, "table", None), getattr(p, "column", None)) for p in _within(figure)]
        named_so = [
            *(m for m in snapshot.metrics if m.id == figure.metric),
            *(t for t in snapshot.tables if any(t.id == table for table, _ in read)),
            *(columns[place] for place in read if isinstance(place[1], str) and place in columns),
        ]
        found.numbers |= {n for k in named_so for n in _numbers_in(f"{k.label} {k.name}")}
    return found


def _of_metric(snapshot: KnowledgeSnapshot, figure: Measure) -> list[Condition]:
    """The conditions of the metric a figure is."""
    return [
        Condition(table=m.table, column=f.column, op=f.op, value=f.value)
        for m in snapshot.metrics
        if m.id == figure.metric
        for f in m.filters
    ]


def _keep(
    ends: dict[tuple[str, str], _Ends], condition: Condition, column: ColumnKnowledge | None
) -> list[str]:
    """The days a condition keeps rows of put with its column's; its values that write none."""
    apart = []
    ranged = condition.op == "between"
    for place, value in enumerate(_values(condition)):
        written = _written(value, column)
        if written is None:
            apart.append(value)
            continue
        first, last = written
        hour = _hour(value)
        kept = ends[condition.table, condition.column]
        if condition.op in _FROM and not (ranged and place):
            # Past an hour of a day, or before one, that day's rows are kept too.
            start = last + _DAY if condition.op == ">" and not hour else first
            kept.first.add(start)
            if hour:
                kept.starts[start] = max(hour, kept.starts.get(start, hour))
        if condition.op in _TO and not (ranged and not place):
            stop = first - _DAY if condition.op == "<" and not hour else last
            kept.last.add(stop)
            if hour:
                kept.stops[stop] = min(hour, kept.stops.get(stop, hour))
            elif condition.op == "<":
                kept.before.add(stop)
    return apart


def _hour(value: str) -> str:
    """The hour a condition's value writes after its day ("09:00"): none of a day's first or last
    minute, which bound it as the day does."""
    clock = _CLOCK.match(value.strip()[10:]) if day_written(value) is not None else None
    hour = f"{clock[1]}:{clock[2]}" if clock is not None else ""
    return "" if hour in ("00:00", "23:59") else hour


def _months_of_years(
    conditions: Iterable[Condition], columns: dict[tuple[str, str], ColumnKnowledge]
) -> Iterator[_Ends]:
    """The days of a year's months where each is a number in a column of its own of one table
    ("year = 2026 and month in (4, 5, 6)"): of one year, and of months one after another."""
    years: dict[str, set[int]] = defaultdict(set)
    months: dict[tuple[str, str], set[int]] = {}
    for c in conditions:
        column = columns.get((c.table, c.column))
        values = [value.strip() for value in _values(c)]
        if _amount(column) or _dated(column):
            continue
        if c.op in ("=", "in") and all(_YEAR.fullmatch(value) for value in values):
            years[c.table] |= {int(value) for value in values}
        elif c.op != "like" and all(_MONTH_NUMBER.fullmatch(value) for value in values):
            numbers = [int(value) for value in values]
            kept = {n for n in range(1, 13) if _compared(n, c.op, numbers)}
            months[c.table, c.column] = kept & months.get((c.table, c.column), kept)
    for (table, _), kept in months.items():
        alone = [place for place, _ in months].count(table) == 1 and len(years[table]) == 1
        if alone and kept and kept == set(range(min(kept), max(kept) + 1)):
            (year,) = years[table]
            last = calendar.monthrange(year, max(kept))[1]
            yield _Ends({date(year, min(kept), 1)}, {date(year, max(kept), last)})


def _compared(number: int, op: str, values: list[int]) -> bool:
    """Whether a condition of `op` keeps a number."""
    low, high = values[0], values[-1]
    return {
        "between": low <= number <= high,
        ">": number > low,
        ">=": number >= low,
        "<": number < low,
        "<=": number <= low,
    }.get(op, number in values)


def _count(found: _Dates, kept: _Ends) -> None:
    """The numbers and the times of one column's ends. An end by itself is said by its own day or
    by the one beside it ("after 1992", from 1993-01-01), except of rows that end before a day:
    before 2026-04-01 is every row there was till then, and no month of March."""
    found.days |= kept.first | kept.last
    for clock in (*kept.starts.values(), *kept.stops.values()):
        hour, minute = map(int, clock.split(":"))
        found.numbers |= {hour, hour % 12 or 12, minute} - {0}
    now = asked_day()
    if now is not None and all(last >= now - _DAY for last in kept.last):
        found.since |= kept.first
    if kept.first and kept.last:
        for first, last in ((a, b) for a in kept.first for b in kept.last if a <= b):
            found.numbers |= _numbers(first, last)
            found.spans.append((first, last))
        return
    for day in kept.first:
        found.numbers |= _numbers(day, None) | _numbers(None, day - _DAY)
        found.ends |= {day, day - _DAY}
    for day in kept.last:
        found.numbers |= _numbers(day + _DAY, None)
        found.ends.add(day + _DAY)
        if day not in kept.before:
            found.numbers |= _numbers(None, day)
            found.ends.add(day)


def _names_a_date(term: BaseModel, columns: dict[tuple[str, str], ColumnKnowledge]) -> bool:
    """Whether what a term means reads a column of dates."""
    return any(
        _dated(columns.get((getattr(part, "table", None) or "", getattr(part, name, None) or "")))
        for part in _within(term)
        for name in ("column", "time_column")
    )
