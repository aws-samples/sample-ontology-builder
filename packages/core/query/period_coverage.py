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
to be the question's. One that writes numbers ("2026년 3월", "last 30 days") is held by days of one
of those numbers, or by as long a time; one that writes none ("지난달", "recently") by any date. No
word is read here as a month, a length or a side of a day: what is found is that nothing in the
spec can be the period, never that something is: "March" and "until March" are one to it, and the
answer says which days it counted. A figure beside others that no date keeps may be asked over all
of time ("and all members"): it is answered, said to be of every date, unless its own name says a
period its dates do not hold ("March sales").
"""

import calendar
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from pydantic import BaseModel

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot
from core.query.counted_days import counted, counted_by, day_written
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
# A year or a month a condition writes with no day of it: "2026", "2026-03", "202603".
_YEAR = re.compile(r"(19|20|21)\d\d")
_MONTH = re.compile(r"((?:19|20|21)\d\d)-?(0[1-9]|1[0-2])")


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
    """What dates keep a figure's rows by: whether any does, the numbers its days are written by,
    the times between them, and the days themselves."""

    dated: bool = False
    numbers: set[int] = field(default_factory=set)
    spans: list[tuple[date, date]] = field(default_factory=list)
    days: set[date] = field(default_factory=set)

    def hold(self, quote: str) -> bool:
        said = _numbers_in(quote)
        if not said:
            return self.dated
        # So many quarters are three times as many months. A length of time is held from a day to
        # the day asked too.
        lengths = said | {3 * n for n in said if n <= _QUARTERS}
        return (
            bool(said & self.numbers)
            or any(counted(first, last, n) for first, last in self.spans for n in lengths)
            or any(counted_by(n, self.days) for n in lengths)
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
    of_any = [whole, *(dates for _, dates in kept)]
    return Unheld(
        tuple(q for q in asked if not any(dates.hold(q) for dates in of_any)),
        tuple(
            figure.label
            for figure, dates in kept
            if any(_names(figure.label, q) and not dates.hold(q) for q in asked)
        ),
    )


def said(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Note]:
    """The days each figure is of, where the question's periods are the figures' own: those its
    conditions keep of each date, and that a figure beside them is of every date there is."""
    if not periods_said(None, spec) or not _each_its_own(spec):
        return []
    whole, kept = _figures(snapshot, spec)
    of_days: dict[tuple[str, date | None, date | None], list[str]] = defaultdict(list)
    for figure, _ in kept:
        for days in _own_days(snapshot, spec, figure):
            of_days[days].append(figure.label)
    of_all = [figure.label for figure, dates in kept if not (dates.dated or whole.dated)]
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
        f"{where} 계산에 없습니다: {', '.join(words)}. 모든 측정이 한 기간이면 period나 "
        "period_relative에 적고, 측정마다 다르면 그 측정의 filters에 그 기간의 날짜 컬럼을 시작과 "
        "끝으로 적으세요. 끝만 말한 기간(3월까지)이면 그 마지막 날을 <=로 적습니다."
    )


def _each_its_own(spec: QuerySpec) -> bool:
    """Whether the periods of a spec, if it has any, are its figures' own: none is said of all."""
    of_all = spec.period or spec.period_relative or (spec.over is not None and spec.over.period)
    return spec.answerable and not spec.parts and not of_all


def _figures(
    snapshot: KnowledgeSnapshot, spec: QuerySpec
) -> tuple[_Dates, list[tuple[Measure, _Dates]]]:
    """The dates that keep every row a spec counts, and those of each of its figures (of one
    counted again over groups, the figures within)."""
    inner = spec.over
    shared: list[Any] = [value for name, value in spec if name not in ("measures", "over")]
    if inner is not None:
        # What the outer question keeps of the rows counted within it, and its other parts.
        shared += [spec.measures, *(value for name, value in inner if name != "measures")]
    columns = _columns(snapshot)
    whole = _dates(snapshot, columns, shared, spec.used_terms, None)
    whole.dated = whole.dated or _in_time(spec)
    return whole, [
        (m, _dates(snapshot, columns, [*shared, m], m.used_terms, m))
        for m in (inner or spec).measures
        if m.derive is None
    ]


def _columns(snapshot: KnowledgeSnapshot) -> dict[tuple[str, str], ColumnKnowledge]:
    return {(t.id, c.name): c for t in snapshot.tables for c in t.columns}


def _own_days(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, figure: Measure
) -> list[tuple[str, date | None, date | None]]:
    """The label of each date a figure's own conditions and its question's keep days of, with the
    first and the last of them: of dates of its own rows, each bounded by one value at a time."""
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
            max(kept.first, default=None),
            min(kept.last, default=None),
        )
        for place, kept in ends.items()
        if place not in listed
    ]


def _said(first: date | None, last: date | None) -> Note:
    """Days by their ends, both counted."""
    if first is None:
        return note("days.to", end=str(last))
    if last is None:
        return note("days.from", start=str(first))
    return note("days.range", start=str(first), end=str(last))


def _names(label: str, quote: str) -> bool:
    """Whether a figure's name says the words of a period, their spacing and case aside."""
    named, said = ("".join(text.split()).casefold() for text in (label, quote))
    return said in named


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


def _written(value: str, column: ColumnKnowledge | None) -> tuple[date, date] | None:
    """The first and the last day a condition's value writes: a day, a month, or a year (a
    column of amounts or of ids holds neither a year nor a month)."""
    text = value.strip().rstrip("%").rstrip("-")
    if (day := day_written(text)) is not None:
        return day, day
    if column is not None and column.role in ("measure", "identifier"):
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


def _numbers(first: date | None, last: date | None) -> set[int]:
    """The numbers a time from `first` to `last` is said by, one of them without the other: the
    years of its ends; of no whole years, their months, the quarters it is whole ones of, and the
    week it is; of no whole months, their days."""
    days = [d for d in (first, last) if d is not None]
    found = {n for d in days for n in (d.year, d.year % 100)}
    if _whole(first, last, 12):
        return found
    found |= {(d.month - 1) // n + 1 for n in (1, 3) if _whole(first, last, n) for d in days}
    if _whole(first, last, 1):
        return found
    if first is not None and last is not None and (last - first).days == 6:
        found.add(first.isocalendar().week)
    return found | {n for d in days for n in (d.month, d.day)}


@dataclass
class _Ends:
    """The first and the last days a column's conditions keep rows of, and those of the last
    that a condition says by the day after ("<")."""

    first: set[date] = field(default_factory=set)
    last: set[date] = field(default_factory=set)
    before: set[date] = field(default_factory=set)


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
    for condition in (c for c in conditions if c.op in _FROM | _TO):
        column = columns.get((condition.table, condition.column))
        found.dated = found.dated or _dated(column)
        for value in _keep(ends, condition, column):
            # A month or a week kept in a column of its own, or so many days in one of days.
            if column is None or column.role != "identifier":
                found.numbers |= _numbers_in(value)
    for kept in ends.values():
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
    values = condition.value if isinstance(condition.value, list) else [condition.value]
    for place, value in enumerate(values):
        written = _written(value, column)
        if written is None:
            apart.append(value)
            continue
        first, last = written
        kept = ends[condition.table, condition.column]
        if condition.op in _FROM and not (ranged and place):
            kept.first.add(last + _DAY if condition.op == ">" else first)
        if condition.op in _TO and not (ranged and not place):
            kept.last.add(first - _DAY if condition.op == "<" else last)
            if condition.op == "<":
                kept.before.add(first - _DAY)
    return apart


def _count(found: _Dates, kept: _Ends) -> None:
    """The numbers and the times of one column's ends. An end by itself is said by its own day or
    by the one beside it ("after 1992", from 1993-01-01), except of rows that end before a day:
    before 2026-04-01 is every row there was till then, and no month of March."""
    found.days |= kept.first | kept.last
    if kept.first and kept.last:
        for first, last in ((a, b) for a in kept.first for b in kept.last if a <= b):
            found.numbers |= _numbers(first, last)
            found.spans.append((first, last))
        return
    for day in kept.first:
        found.numbers |= _numbers(day, None) | _numbers(None, day - _DAY)
    for day in kept.last:
        found.numbers |= _numbers(day + _DAY, None)
        if day not in kept.before:
            found.numbers |= _numbers(None, day)


def _names_a_date(term: BaseModel, columns: dict[tuple[str, str], ColumnKnowledge]) -> bool:
    """Whether what a term means reads a column of dates."""
    return any(
        _dated(columns.get((getattr(part, "table", None) or "", getattr(part, name, None) or "")))
        for part in _within(term)
        for name in ("column", "time_column")
    )
