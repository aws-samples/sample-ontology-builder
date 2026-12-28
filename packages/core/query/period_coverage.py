"""The periods a question states that a spec, saying them by its conditions, holds for no figure:
sent back once, as a condition the question states by a number and the spec holds nowhere is
(condition_coverage), and read so again, not answered here (period.unheld). And the days each
figure is of where they are its own (said), told with the answer.

A spec writes the question's one period as its own (QuerySpec.period, period_relative): every
figure's, its days checked where they are read (relative_days). Where the figures' periods differ
("March and April sign-ups") each says its own by conditions on a date, and nothing looked for the
period in them: a figure no date keeps counts every day there is, and one kept by another date
than the one asked (the sign-ups of March, by birthdays before 1993) reads as the month's
(2026-12-24, four shapes answered with other rows' counts).

A question may state another beside the one that is every figure's: "opened in March and closed in
May", or a month against the one before it. A spec has one period, so the other is a condition's,
or a figure's moved to it (Measure.period_shift), and is looked for there (_beside_its_own). It was
looked for among the words of the spec's periods alone: written right, such a question was told
that it states no such day, and refused (the review of 2026-12-27). It was not looked for at all
beside a period said without its year ("opened in March and closed in May"), whose days code
finds: with the May left out, the count of all March's was answered (2026-12-28).

Which words state a period is the writer's to list (QuerySpec.stated, kind period); each is checked
to be the question's. One that writes numbers ("2026년 3월", "last 30 days") is held by days said by
one of those numbers, or by as long a time; one that writes none ("지난달", "recently") by any date.
A month by its English name is its number, as 3월 and 3月 write it: "March 2026" was held by any day
of that year. No other word is read here, as a length or a side of a day: what is found is that
nothing in the spec can be the period, never that something is: "March" and "until March" are one
to it, and the answer says which days it counted. A figure beside others that no date keeps may be
asked over all of time ("and all members"): it is answered, said to be of every date, unless its
own name says a period its dates do not hold ("March sales").

An end by itself may be all a period asks, or the period with its other end left out: `< 2026-04-01`
is "until March" written right, and March without its first day. So is one on the first or the last
day of a year, which the year says ("since January", "until December"). The writer is told which
rows those are and asked which of the two it is, once, and what it writes so again is answered
(Unheld.ends; the review of 2026-12-27: "until March" was refused, however often it was written
right). Of the others ("until March" by its last day) the answer says which days it counted.

A figure made of two (a rate, a change, a difference) is of the period only where both are of the
rows it is asked of: the share of grade G in March's sign-ups, the month left out below, reads as
March's grade G sign-ups in all members, and only the question says which. One of the two without
the period the other holds is asked about once, whatever was sent back before (one_sided). Written
so again, it is what was asked, the other figure said to be of every date. Written with the period
on the other side alone, it is neither, and not answered here. Its writer is told to leave the
figure of the period be, so the days of that one are held against those it was first read by
(read_again): the same days are the next reading's to answer, and days gone, the month of every
year left of them and all else as it was, are the first's. Other days, or those of another date,
are a mistake mended or one made: neither is answered here.

A rate a document defines says its own dates, and one of its figures alone may be of them ("the
first half's cancellation rate": those that ended in it, in all). It is asked about the periods
its name does not say, for its dates can be read as those ("the first half's cancellation rate of
those begun in January", or this year): said of the reference to it, they hold for all it counts.

A metric divided by another (`divide_by`, the question's or the catalog's: sales over orders) says
its rows of the first alone, so "March's sales per order", its month a condition of the figure,
counts March's sales over every order (the review of 2026-12-25: 0.3875 for 38.75, said to be of
March's rows). It is asked about once as well. Written so again it is answered where the two count
one thing, March's share of all, and not where they do not: over all there are, a rate is written
as the two figures it is made of. The answer says the days of each of the two.

The days are read however a table keeps them: a date, a year or a month written as one value
(202603, 2026/03), a year and its months each a number in a column of its own, a year among other
letters (FY2025, 2026Q3). And however a period is said: "2023, 2024 and 2025" is one time from the
first of them to the last, the last 5 years may begin with a January, 202603 is March of its year,
and the 90 of "1980~90년대" is a year too (the reviews of 2026-12-25: right specs, sent back and
then left to a later path). A time the calendar has no number for (a school term, a third round of
applications) is held by its year. A value the question names beside its periods ("the 2025
edition") is no date and no number of theirs.
"""

import calendar
import re
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from collections.abc import Set as AbstractSet
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import permutations
from typing import Any, Literal

from pydantic import BaseModel

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, MetricKnowledge
from core.query.counted_days import asked_day, counted, counted_by, day_written
from core.query.held import held_of, split_tag, tag_of
from core.query.notes import Note, note
from core.query.plan.errors import ResolveError
from core.query.plan.periods import relative_days, said_in, shifted_period
from core.query.relative_days import PeriodAsked, others_said, periods_asked, resolved
from core.query.spec import (
    Condition,
    ConditionTree,
    Dimension,
    During,
    LabelBranch,
    Measure,
    Period,
    QuerySpec,
    RelativePeriod,
    RowsIn,
    Window,
    comes_to,
)

_NUMBER = re.compile(r"\d+")
# Conditions that keep the rows of some values (not those that leave some out).
_FROM = frozenset({"=", "in", "like", "between", ">", ">="})
_TO = frozenset({"=", "in", "like", "between", "<", "<="})
_DAY = timedelta(days=1)
# The most days a month has: a number past it, beside a year, is no day and no month.
_DAYS = 31
# The most quarters a length of time is read as (three years of them).
_QUARTERS = 12
_NO_PERIOD = {"period": None}
# What a reading says of itself and of the question, beside what it computes.
_TOLD = ("reason", "said", "stated", "restricting", "outputs", "rules_unheld", "time_sense")
# A year or a month a condition writes with no day of it: "2026", "2026-03", "2026/03", "202603".
_YEAR = re.compile(r"(?:19|20|21)\d\d")
_MONTH = re.compile(r"((?:19|20|21)\d\d)[-/.]?(0[1-9]|1[0-2])")
# A year among other letters: "FY2025", "2026Q3".
_YEAR_WITHIN = re.compile(r"(?<!\d)(?:19|20|21)\d\d(?!\d)")
# The month of a year, a number of its own ("3", "03"); the hour and minute written after a day.
_MONTH_NUMBER = re.compile(r"0?[1-9]|1[0-2]")
_CLOCK = re.compile(r"[ T]([01]\d|2[0-3]):([0-5]\d)")
# A word that may name a month in full or by its first letters.
_MONTH_WORD = re.compile(r"(?<!\w)[a-z]{3,}(?!\w)")
# What a day is in: its place among the years, the quarters, the months or the days there are, the
# numbers one of them is said by, and how many there are before a number is said again.
_UNITS: tuple[tuple[Callable[[date], int], Callable[[int], set[int]], int], ...] = (
    (lambda d: d.year, lambda n: {n, n % 100}, 100),
    (lambda d: d.year * 4 + (d.month - 1) // 3, lambda n: {n % 4 + 1}, 4),
    (lambda d: d.year * 12 + d.month - 1, lambda n: {n % 12 + 1}, 12),
    (lambda d: d.toordinal(), lambda n: {date.fromordinal(n).day}, 31),
)


# An end by itself: every row there is from a day on, or till it.
End = tuple[date, Literal["from", "till"]]


@dataclass(frozen=True)
class Unheld:
    """The periods of the question that the dates of no figure hold, and the figures named by one
    that their own dates do not. And those that are a metric over another, for what is told. Apart
    from both, the periods an end by itself may be (`ends`), each with that end: "until March" is
    before April 1, and so is March with its first day left out. Where they are said beside a
    period that is every figure's, the part of the spec that one is written in (`beside`), and the
    days code found for one said relative to now (`found`)."""

    periods: tuple[str, ...] = ()
    figures: tuple[str, ...] = ()
    over: tuple[str, ...] = ()
    ends: tuple[tuple[str, End], ...] = ()
    beside: str | None = None
    found: Period | None = None

    def __bool__(self) -> bool:
        return bool(self.periods or self.figures or self.ends)


def held_by_days(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> bool:
    """Whether the spec lists a period of the question's, holds each it lists, and counts a figure
    of rows some days keep: by a date of theirs, of a row each belongs to, or of those each has in
    another table ("ordered in August"). An end by itself that may be a period is held: it is asked
    about where the periods are looked for, before this (Unheld.ends)."""
    asked, lost = periods_said(None, spec), unheld(snapshot, None, spec)
    if not asked or not _each_its_own(spec) or lost.periods or lost.figures:
        return False
    _, kept = _figures(snapshot, spec, None, asked)
    return any(dates.days for dates in kept.values())


@dataclass(frozen=True)
class OneSided:
    """A figure made of two others, one alone of which is of periods the question states: their
    words, the name of the figure no date keeps, and whether that is the second of the two. The
    place of the one that is of them. And what makes it: the spec (`made`), a definition, or a
    metric over another, a `share` where the question divides a thing by all of it, or a `rate`."""

    label: str
    periods: tuple[str, ...]
    without: str
    second: bool
    of: int
    kind: Literal["made", "defined", "share", "rate"] = "made"

    def asked_in(self, told: Iterable[OneSided]) -> bool:
        """Whether it was asked about so: each period, in as many words or not, left out on the
        same side."""
        before = [q for one in told if one.second == self.second for q in one.periods]
        return all(any(_names(q, b) or _names(b, q) for b in before) for q in self.periods)


@dataclass(frozen=True)
class ReadAgain:
    """What the reading after one asked about figures made of two is (read_again): that one with
    nothing new but how their period is said, by the same days (`same`) or with its days gone, so
    that the `first` is what was asked; or one of other days (`moved`, the periods of them)."""

    same: bool = False
    first: bool = False
    moved: tuple[str, ...] = ()


# A column, by its table and its name. A time, by its first and its last day, each with the hour
# written of it.
_Place = tuple[str, str]
_Time = tuple[date, str, date, str]


@dataclass
class _Dates:
    """What dates keep a figure's rows by: whether any does, the numbers its days are said by, the
    times they are of (the first and the last day, or the one an open end is said by), those that
    run till now (`since`, their first days), the days themselves, the ends by themselves that may
    be a period none of those is (`alone`, by the numbers that would say it), and the times each
    column keeps (_times); and the words that keep them by a value of no number ("spring"), and
    those the question names beside its periods."""

    dated: bool = False
    numbers: set[int] = field(default_factory=set)
    spans: list[tuple[date, date]] = field(default_factory=list)
    ends: set[date] = field(default_factory=set)
    since: set[date] = field(default_factory=set)
    days: set[date] = field(default_factory=set)
    alone: dict[End, set[int]] = field(default_factory=dict)
    times: dict[_Place, frozenset[_Time]] = field(default_factory=dict)
    words: set[str] = field(default_factory=set)
    named: set[str] = field(default_factory=set)

    def hold(self, quote: str, beside: AbstractSet[int] = frozenset()) -> bool:
        """Whether these can be the period `quote` says, `beside` the numbers of the question's
        others: by its year and by the rest of it, each by one of its numbers. A value of no
        number may be the rest ("märz" for "2026년 3월"), so it is not looked for beside one, nor
        in a time the calendar has no number for ("2026년 1학기", March to August)."""
        said = _numbers_said(quote)
        if not said:
            return self.dated or any(_says(quote, word) for word in self.words)
        if _spelled(quote, self.days | self.ends):
            return True
        years = {n for n in said if _YEAR.fullmatch(str(n))}
        # Of the years a time has, another may be said by its last two digits ("1980~90년대").
        short = {
            year % 100
            for first, last in self.spans
            for year in range(first.year, last.year + 1)
            if year % 100 > _DAYS
        }
        rest = said - years - short
        if not years or not rest or self.words:
            return self._said_by(said, beside)
        # The first and the last day of whole years are said by the years, and by their own dates
        # once the year is said ("2026년 1월 1일부터 12월 31일까지").
        times = [*self.spans, *((day,) for day in self.ends)]
        return self._said_by(years, beside) and (
            self._said_by(rest, beside)
            or any(not _numbered(*span) for span in self.spans)
            or any(all(_written_by(day) & rest for day in time) for time in times)
        )

    def end_of(self, quote: str) -> End | None:
        """The end by itself that may be a period these do not `hold`: "until March" of rows before
        April 1. March may be written so too, its first day left out."""
        return next(
            (
                end
                for end, numbers in sorted(self.alone.items())
                if _Dates(dated=True, numbers=numbers).hold(quote)
            ),
            None,
        )

    def may_hold(self, quote: str, beside: AbstractSet[int] = frozenset()) -> bool:
        """Whether these hold a period, or have an end by itself that may be it."""
        return self.hold(quote, beside) or self.end_of(quote) is not None

    @property
    def bounded(self) -> bool:
        """Whether a date keeps rows, or a year the question names beside its periods ("FY2025"):
        that is no period of its own to say, and no figure of it is of every date."""
        return self.dated or any(_YEAR_WITHIN.search(value) for value in self.named)

    def of(self, periods: Iterable[str]) -> bool:
        """Whether they keep rows by a date, or by a number or a word of the periods: a month
        kept as a number in a column of its own is of no date, and of the period."""
        return self.bounded or any(
            _numbers_said(q) & self.numbers or any(_says(q, word) for word in self.words)
            for q in periods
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


def unheld(
    snapshot: KnowledgeSnapshot,
    question: str | None,
    spec: QuerySpec,
    asked_ends: Collection[End] = (),
) -> Unheld:
    """The periods of the question the spec's dates do not hold: of one whose period is every
    figure's, those said beside it (_beside_its_own). None of one that answers nothing, and of one
    that lists no period of the question. An end by itself is the period where its writer was asked
    of that end (`asked_ends`, Unheld.ends) and wrote it again."""
    listed, second = periods_said(question, spec), not _each_its_own(spec)
    asked, found = _beside_its_own(snapshot, question or "", spec) if second else (listed, None)
    if not asked:
        return Unheld()
    own_aside = _NO_PERIOD | {"over": spec.over and spec.over.model_copy(update=_NO_PERIOD)}
    dated = spec.model_copy(update=own_aside | {"period_relative": None}) if second else spec
    whole, kept = _figures(snapshot, dated, question, listed)
    for place, days in _moved(spec, found).items():
        _count(kept[place], days)
    numbers = {n for quote in asked for n in _numbers_said(quote)}
    measures = (spec.over or spec).measures
    may_be: list[tuple[str, End]] = []

    def held(quote: str, beside: AbstractSet[int], by: Collection[_Dates]) -> bool:
        """Whether some dates hold a period, or have an end by itself that may be it: put with
        `may_be` unless its writer was asked of it."""
        if any(d.hold(quote, beside) for d in by):
            return True
        ends = [end for d in by if (end := d.end_of(quote)) is not None]
        if ends and not any(end in asked_ends or (quote, end) in may_be for end in ends):
            may_be.append((quote, ends[0]))
        return bool(ends)

    def lost(place: int, figure: Measure) -> bool:
        """Whether a figure is named by a period that neither its own dates nor those of one it
        is made of hold, beside the numbers of its name ("1월, 2월, 3월 가입자")."""
        # The figures a definition is computed of are named by it, not by what is asked of it.
        if "#" in (tag_of(figure) or ""):
            return False
        beside = _numbers_said(figure.label)
        own = [whole, *(kept[i] for i in comes_to(measures, place))]
        return bool([q for q in asked if _names(figure.label, q) and not held(q, beside, own)])

    # The figures first: an end is the period that names the figure of it.
    figures = tuple(figure.label for place, figure in enumerate(measures) if lost(place, figure))
    return Unheld(
        tuple(q for q in asked if not held(q, numbers, [whole, *kept.values()])),
        figures,
        tuple(m.label for m in measures if _divided_by(snapshot, m) is not None),
        # One said within the words of another ("3월" in "3월까지") is asked of once.
        tuple(
            (quote, end)
            for quote, end in may_be
            if not any(
                end == other and quote != words and _names(words, quote) for words, other in may_be
            )
        ),
        ("period" if spec.period_relative is None else "period_relative") if second else None,
        found,
    )


def _beside_its_own(
    snapshot: KnowledgeSnapshot, question: str, spec: QuerySpec
) -> tuple[list[str], Period | None]:
    """The periods of the question said beside the one that is every figure's: those its words do
    not say, but for one of no number ("last week"), whose days are code's to find and never a
    condition's (relative_days). None where the question is several, each read apart. And the days
    of that one where it is said relative to now, which has no words of its own to compare: it is
    said by those days and by the numbers it writes."""
    if spec.parts or not spec.answerable:
        return [], None
    if (r := spec.period_relative) is None:
        return others_said(question, spec), None
    found, days, now = None, None, asked_day()
    if now is not None:
        with suppress(ResolveError):
            try:
                found = resolved(snapshot, spec, now, question)[0].period
                days = (found.start, found.end) if found is not None else None
            except PeriodAsked:
                # Its year is the person's to say: its months and its days are those of any.
                days = relative_days(r, now)
    return [q for q in periods_asked(question, spec) if not _said_from_now(q, r, days)], found


def _said_from_now(quote: str, r: RelativePeriod, days: tuple[date, date] | None) -> bool:
    """Whether some words say a period that is written relative to now: any of no number, as beside
    stated days (_beside_its_own); and one of a number by a number it writes, or by its days
    (`days`, none where no one said which day it is): their year, the month they are all of, the
    quarters or the months they are whole ones of, or one of the two they begin and end with. A
    month of another year is not it, nor one by the number of a day of it ("May" where the last 3
    months end on the 5th)."""
    said, written = _numbers_said(quote), {r.month, r.day, r.to_month, r.to_day, r.year}
    for words in (r.length, r.from_day and r.from_day.quote):
        written |= _numbers_said(words or "")
    years = {year for day in days or () for year in (day.year, day.year % 100)}
    if years and any(_YEAR.fullmatch(str(n)) and n not in years | written for n in said):
        return False
    # So many weeks, months or years are written in days, and years in months.
    each = (1, 7, 30, 365) if r.relative == "last_n_days" else (1, 12)
    if not said or said & written or any(r.n == n * of for n in said for of in each):
        return True
    if days is None:
        return False
    first, last = days
    of_month = {first.month} if (first.year, first.month) == (last.year, last.month) else set()
    of_whole = _numbers(first, last) if _whole(first, last, 1) else of_month
    return (
        said <= years
        or bool((said - years) & of_whole)
        or any({day.month, day.day} <= said for day in days)
        or _spelled(quote, days)
    )


def _moved(spec: QuerySpec, found: Period | None) -> dict[int, _Ends]:
    """The days of each figure counted in the period before the one that is every figure's (`found`
    where it is said relative to now), or in the same a year before (Measure.period_shift), by its
    place."""
    of = spec.over or spec
    if (own := of.period or spec.period or found) is None:
        return {}
    moved = {place: m.period_shift for place, m in enumerate(of.measures) if m.derive is None}
    days = {at: shifted_period(own.start, own.end, by) for at, by in moved.items() if by}
    return {at: _Ends({first}, {last}) for at, (first, last) in days.items()}


def with_periods_held(
    snapshot: KnowledgeSnapshot, question: str | None, spec: QuerySpec
) -> QuerySpec:
    """A reading with those of the periods it lists that its dates hold: another may be no period,
    a plan or an issue called by its month."""
    lost = unheld(snapshot, question, spec).periods
    stated = [x for x in spec.stated if x.kind != "period" or x.quote not in lost]
    return spec.model_copy(update={"stated": stated})


def one_sided(snapshot: KnowledgeSnapshot, question: str | None, spec: QuerySpec) -> list[OneSided]:
    """The figures made of a period's rows and of rows no date keeps. "The share of grade G in
    March's sign-ups", the month left out below, and "March's grade G sign-ups in all members" are
    written as the same two figures; so are the share of March in this year's, the year left out,
    and in all there are. Which was asked is the writer's to say again (rate_repair), told once.
    Of a definition's, the periods its name does not say; of one made of more than two (a formula,
    or two that are made of others), one that is of them and one that is not. And a metric over
    another, its own conditions of them and the other counted without: a share within the days kept
    of every row is one."""
    asked = periods_said(question, spec)
    if not asked or not _each_its_own(spec):
        return []
    whole, kept = _figures(snapshot, spec, question, asked)
    numbers = {n for quote in asked for n in _numbers_said(quote)}
    measures = (spec.over or spec).measures
    found: list[OneSided] = []
    for m in measures:
        if whole.bounded or m.derive is None:
            continue
        called, tag = _called(snapshot, m), tag_of(m)
        # The figures of rows it comes to, by which of those it reads: of two that one of these
        # is made of, that one is asked about.
        each = [comes_to(measures, x) for x in m.derive.reads()]
        sides = [(side, i) for side, figures in enumerate(each) for i in figures]
        for (one, of), (other, beside) in permutations(sides, 2):
            if kept[beside].bounded or any({of, beside} <= {*figures} for figures in each):
                continue
            lost = [
                q
                for q in asked
                if kept[of].may_hold(q, numbers)
                and not kept[beside].hold(q)
                and not any(_names(name, q) for name in called)
            ]
            if lost:
                second, without = other > one, measures[beside].label
                kind = "made" if tag is None else "defined"
                found.append(OneSided(m.label, tuple(lost), without, second, of, kind))
                if len(sides) > 2:
                    break
    for place, over in _over(snapshot, spec, question, asked).items():
        if over.share and whole.bounded:
            continue
        of_first = [q for q in asked if over.above.may_hold(q, numbers)]
        if lost := [q for q in of_first if not over.under.may_hold(q)]:
            label, kind = measures[place].label, "share" if over.share else "rate"
            found.append(OneSided(label, tuple(lost), over.below.label, True, place, kind))
    return found


def _called(snapshot: KnowledgeSnapshot, figure: Measure) -> list[str]:
    """What the definition a figure is of is called: nothing where it is of none."""
    of = split_tag(tag_of(figure) or "")[0]
    return [
        name
        for term in snapshot.terms
        if (held := held_of(term)) is not None and held.id == of
        for name in (term.term, *term.synonyms)
    ]


def read_again(
    snapshot: KnowledgeSnapshot, question: str | None, first: QuerySpec, again: QuerySpec
) -> ReadAgain:
    """What the reading asked about figures made of two (those of the `first`, one_sided) is. Its
    writer was told to leave the figure of the period be, so the days of that one, with those that
    keep every row (a year may be said there now), are held against what they were:

    - the same days, however they are written: the next reading's where anything else is new; else
      the first's, which lists its period (2 of 72 such replies listed none, so that no days were
      said of their figures) and the table of each figure (1 of 72 left one out);
    - its days gone, the month or the quarter of every year left of them, and nothing else new: the
      first's (asked so of a model, 2026-12-25: 12 of 36 right shares of all came back with their
      March read as every year's);
    - other days, those of another date, or its days gone in a reading that changed more: a mistake
      mended ("until March" read as March, a start as an end) or one made, and nothing here tells
      which, so neither is what was asked;
    - where the first said no date, or the next says no period: the next is looked at as any is."""
    sides = one_sided(snapshot, question, first)
    were, now = ((s.over or s).measures for s in (first, again))
    of_period = {one.of for one in sides}
    left = (
        len(were) == len(now)
        and _rest(again) == _rest(first)
        and all(
            _as_written(was, written, *(["filters"] if place in of_period else []))
            for place, (was, written) in enumerate(zip(were, now, strict=True))
        )
    )
    if not sides or not _each_its_own(again):
        return ReadAgain(same=left)
    # Both by the periods the first lists: the other may have listed none.
    asked = periods_said(question, first)
    columns, beside = _columns(snapshot), _beside(question, asked)
    olds, news = (_figures(snapshot, spec, question, asked)[1] for spec in (first, again))
    dated = {place for place, column in columns.items() if _dated(column)}
    # The figure each is in the next reading: that which the same one made of others reads there.
    pairs = zip(_made(snapshot, were), _made(snapshot, now), strict=False)
    then = {
        (label, was): written
        for (label, reads), (_, read) in pairs
        for was, written in zip(reads, read, strict=False)
    }

    def of(conditions: Sequence[Condition | ConditionTree]) -> _Dates:
        return _dates(snapshot, columns, conditions, (), None, beside)

    days: list[tuple[OneSided, str]] = []
    for one in sides:
        place = then.get((one.label, one.of))
        if place not in news:
            days.append((one, "none"))
            continue
        lost = [c for c in were[one.of].filters if c not in now[place].filters]
        new = [c for c in now[place].filters if c not in were[one.of].filters]
        was, written, said = olds[one.of], news[place], of(new)
        # Nothing but its period is said otherwise: by as few columns as before, and those there
        # are (none can be answered by one there is not), and by no value the question names.
        before = _read(lost)
        left = (
            left
            and before <= columns.keys()
            and len(_read(new)) <= len(before)
            and all(of([c]).of(asked) for c in lost)
            and not said.named
        )
        # By its own conditions, or with the question's; kept by no day that is read (so many
        # days from another date), where it says all it did.
        if (
            any(_days_kept(was, now_of, dated) for now_of in (of(now[place].filters), written))
            if was.times
            else not lost and _as_written(were[one.of], now[place], "filters")
        ):
            days.append((one, "same"))
        elif was.dated and written.dated:
            # The year by a date or a number, and the rest of it by a number: not read as days
            # here, and none of other days either.
            rest = _of_its_year(was, written, dated) and all(written.hold(q) for q in one.periods)
            days.append((one, "none" if rest else "other"))
        elif was.dated and (written.of(asked) or said.numbers or said.words):
            days.append((one, "gone"))
        else:
            days.append((one, "none"))
    how = {found for _, found in days}
    if "other" in how or ("gone" in how and not (left and how <= {"same", "gone"})):
        return ReadAgain(moved=next(o.periods for o, found in days if found in ("other", "gone")))
    return ReadAgain(same=left and how == {"same"}, first="gone" in how)


def with_its_periods(question: str | None, first: QuerySpec, again: QuerySpec) -> QuerySpec:
    """A reading after one asked about figures made of two (read_again), or about the rows a
    definition is asked of (restated_rows), with the periods the first listed where it lists
    none. They are the question's whichever reading lists them, and the first's figures hold
    each. With none, no date is looked for: a reading that dropped the period is answered, and a
    rate a document defines of a table with no time of its own is refused as one of no time (a
    model asked so, 2026-12-25: 3 of 9 right rates were)."""
    if periods_said(question, again):
        return again
    listed = [x for x in first.stated if x.kind == "period"]
    return again.model_copy(update={"stated": [*again.stated, *listed]})


def _made(
    snapshot: KnowledgeSnapshot, measures: Sequence[Measure]
) -> list[tuple[str, tuple[int, ...]]]:
    """The name of each figure made of others, and the places of those of rows it comes to: of a
    metric over another, its own."""
    return [
        (m.label, tuple(of))
        for place, m in enumerate(measures)
        if len(of := comes_to(measures, place)) > 1 or _divided_by(snapshot, m) is not None
    ]


def _days_kept(was: _Dates, now: _Dates, dated: AbstractSet[_Place]) -> bool:
    """Whether the times each column kept rows of are kept yet: by that column, or, where one of
    the two is no date (a year and its month, "202603"), by any. A year said beside a time in it
    is that one's year, not a time of its own."""

    def year_of(place: _Place, times: frozenset[_Time]) -> bool:
        return place not in dated and any(
            others != times
            and all(any(a <= c and d <= b for a, _, b, _ in times) for c, _, d, _ in others)
            for others in was.times.values()
        )

    return all(
        year_of(place, times)
        or any(
            times == others and (at == place or not {at, place} <= dated)
            for at, others in now.times.items()
        )
        for place, times in was.times.items()
    )


def _of_its_year(was: _Dates, now: _Dates, dated: AbstractSet[_Place]) -> bool:
    """Whether the next reading keeps the whole year of each time the first does and no other year,
    by that column or one that is no date: its month may be said beside it by a number."""
    today = asked_day() or date.max

    def in_year(time: _Time, year: _Time) -> bool:
        (first, _, last, _), (start, _, end, _) = time, year
        return (
            start <= first
            and last <= end
            and start.year == min(end, today).year
            and _whole(start, None if end == date.max else end, 12)
        )

    def years_of(times: frozenset[_Time], years: frozenset[_Time]) -> bool:
        return all(any(in_year(time, year) for year in years) for time in times) and all(
            any(in_year(time, year) for time in times) for year in years
        )

    return bool(was.times) and all(
        any(
            years_of(times, years)
            for at, years in now.times.items()
            if at == place or not {at, place} <= dated
        )
        for place, times in was.times.items()
    )


def _rest(spec: QuerySpec) -> dict[str, Any]:
    """A reading but for its figures, the names of its groups and what it says of itself and of the
    question; of the sense of time, whether it reads its rows as they are at a time (_in_time)."""
    aside: dict[str, Any] = dict.fromkeys(_TOLD, True) | {"dimensions": {"__all__": {"label"}}}
    aside |= {"over": {"measures"}} if spec.over is not None else {"measures": True}
    return spec.model_dump(exclude=aside) | {"in_time": _in_time(spec)}


def _read(conditions: Sequence[Condition | ConditionTree]) -> set[tuple[str, str]]:
    """The columns some conditions keep rows by."""
    return {
        (part.table, part.column)
        for condition in conditions
        for part in _within(condition)
        if isinstance(part, Condition)
    }


def _as_written(was: Measure, now: Measure, *but: str) -> bool:
    """Whether a figure is written as it was, its name and a table it leaves out aside."""
    aside = {"label", *but} | ({"table"} if now.table is None else set())
    return now.model_dump(exclude=aside) == was.model_dump(exclude=aside)


def still_unheld(
    snapshot: KnowledgeSnapshot,
    question: str,
    spec: QuerySpec,
    told: Sequence[OneSided],
    asked_ends: Collection[End] = (),
) -> tuple[str, ...]:
    """The periods (or the figures named by one) a reading does not hold when it is to answer:
    those no date of it does; those an end by itself may be, where its writer was not asked of it
    (`asked_ends`); else those of a figure made of two that is of them on one side alone and was
    not `told` of so. Written again as it was told of, it is what was asked: but for a metric over
    another thing, which is written as two where that other is of every date."""
    lost = unheld(snapshot, question, spec, asked_ends)
    if lost or not told:
        return lost.periods or lost.figures or tuple(q for q, _ in lost.ends)
    sides = one_sided(snapshot, question, spec)
    return next((s.periods for s in sides if s.kind == "rate" or not s.asked_in(told)), ())


def said(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str | None = None,
    apart: Collection[int] = (),
) -> list[Note]:
    """The days each figure is of, where the question's periods are the figures' own: those its
    conditions keep of each date, and that a figure beside one of a period is of every date. Of a
    metric over another whose own conditions are of the periods, the days of each of the two.
    `apart`: the figures of a question whose sense of time is not that of all of them
    (settle.SenseReading): the days of each are said whether or not it lists a period, and
    beside one of all of them too."""
    asked = periods_said(None, spec)
    if apart:
        spec = spec.model_copy(update={"time_sense": "unstated"})
    elif not asked or not _each_its_own(spec):
        return []
    whole, kept = _figures(snapshot, spec, question, asked)
    measures = (spec.over or spec).measures
    over = _over(snapshot, spec, question, asked)
    # Each part of a figure, by what it is called: the whole of it, or one of its two.
    parts: list[tuple[str, int, Measure, _Dates]] = []
    for place, dates in kept.items():
        figure, two = measures[place], over.get(place)
        if two is None or not two.own.of(asked):
            parts.append(("", place, figure, dates))
            continue
        below = Measure(label=figure.label, metric=two.below.id)
        parts.append(("ratio.numerator", place, figure, dates))
        parts.append(("ratio.denominator", place, below, two.under))
    of_days: dict[tuple[str, str, str, str], list[str]] = defaultdict(list)
    of_all: dict[str, list[str]] = defaultdict(list)
    for part, place, figure, dates in parts:
        for days in _own_days(snapshot, spec, figure):
            of_days[part, *days].append(figure.label)
        # (A figure the state asked is of is of its day, which the plan says.)
        if not (whole.bounded or dates.of(asked)) and (place in apart or not apart):
            of_all[part].append(figure.label)

    def named(part: str, labels: Sequence[str]) -> Note | str:
        return note(part, measure=", ".join(labels)) if part else ", ".join(labels)

    return [
        *(
            note("sense.dated_by", measure=named(part, labels), column=column, days=_said(*days))
            for (part, column, *days), labels in of_days.items()
        ),
        *(
            note("sense.undated", measure=named(part, labels))
            for part, labels in of_all.items()
            if sum(map(len, of_all.values())) < len(parts)
        ),
    ]


def repair(found: Unheld) -> str:
    """What the model is told of the periods its dates do not hold, and of those an end by itself
    may be."""
    told = [_absent_repair(found)] if found.periods or found.figures else []
    return "\n".join([*told, *(_end_repair(quote, *end) for quote, end in found.ends)])


def _end_repair(quote: str, day: date, side: Literal["from", "till"]) -> str:
    """Of an end by itself: the rows it keeps, and the two questions it may be. Which was asked is
    its writer's to read."""
    of, other, op = ("까지", "시작", ">=") if side == "till" else ("부터", "끝", "<=")
    return (
        f"이 스펙은 질문의 '{quote}'을(를) {other} 없이 적어 {day}{of}의 모든 행을 셉니다. "
        f"질문이 그날{of}의 모든 행을 물었으면 이 조건을 그대로 두고, 그 기간의 행만 물었으면 "
        f"그 {other}을 {op}로 더 적으세요."
    )


_ABSENT = (
    "그 기간으로 거르는 조건이 없으면, 모든 측정이 한 기간일 때는 period나 period_relative에 적고, "
    "측정마다 다르면 그 측정의 filters에 그 기간의 날짜 컬럼을 시작과 끝으로 적으세요. 끝만 말한 "
    "기간(3월까지)이면 그 마지막 날을 <=로 적습니다. 그 기간의 행만 남기는 조건이 이미 있으면 "
    "period를 더하지 말고 그대로 두세요."
)
# Of one said beside the period that is every figure's: in its place, of the same rows, of another
# figure's, or against it.
_BESIDE = (
    "{own}에는 다른 기간이 적혀 있습니다. 질문이 그 기간 대신 이 기간을 물었으면 {own}를 고쳐 "
    "적으세요(연도와 함께 말한 날짜는 period, 연도 없는 날짜(7월, 7월 3일)는 period_relative). 한 "
    "행에 두 기간이 함께 걸리면(3월에 접수해 5월에 완료) {own}는 그대로 두고, 이 기간은 filters에 "
    "그 날짜 컬럼의 시작과 끝으로 적으세요(다른 테이블에 있는 행의 날짜면 rows_in의 filters에). "
    "측정마다 기간이 다르면(3월 가입과 4월 가입) {own}를 비우고 측정마다 제 filters에 적으세요. "
    "앞 기간이나 1년 전과 견주는 수치면 그 측정의 period_shift로 적습니다."
)
# And beside days code finds: which they are, for the year of another said without one.
_ITS_YEAR = (
    " {own}의 날은 {start}~{end}입니다. 이 기간의 해를 질문이 말하지 않았으면 그 날에 맞는 해로 "
    "적으세요."
)


def _absent_repair(found: Unheld) -> str:
    """Of those no date holds: of a metric over another, that a condition of the figure is the
    numerator's alone."""
    words = [f"'{q}'" for q in found.periods or found.figures]
    where = "질문이 말한 기간이" if found.periods else "이름에 기간이 있는 다음 측정에 그 기간이"
    how = _BESIDE.format(own=found.beside) if found.beside else _ABSENT
    if (days := found.found) is not None:
        how += _ITS_YEAR.format(own=found.beside, start=days.start, end=days.end)
    return f"{where} 계산에 없습니다: {', '.join(words)}. {how}" + (
        f" 지표를 지표로 나눈 측정({_quoted(found.over)})의 filters는 나뉘는 수(분자)에만 "
        "걸립니다. 측정마다 기간이 다르면 그 측정은 분자와 분모를 각각 측정으로 적고 둘 다의 "
        f"filters에 그 기간을 적은 뒤 derive의 ratio로 나누세요. {_NUMERATOR}"
        if found.over
        else ""
    )


def rate_repair(rates: Sequence[OneSided]) -> str:
    """What the model is told of the figures made of a period's rows and of every date's. Which
    question each is stays the writer's to read, and the shapes are told, no words of a business."""
    told = (
        (("made",), _made_repair),
        (("defined",), _defined_repair),
        (("share", "rate"), _over_repair),
    )
    return "\n".join(
        say(of) for kinds, say in told if (of := [r for r in rates if r.kind in kinds])
    )


def _quoted(words: Iterable[str]) -> str:
    return ", ".join(f"'{q}'" for q in words)


def _defined_repair(rates: Sequence[OneSided]) -> str:
    """Of those a definition says: the reference to it is what says of which rows it is counted."""
    each = ", ".join(f"'{r.label}'({_quoted(r.periods)})" for r in rates)
    return (
        "다음 측정은 정의를 id로 가리킨 계산인데, 질문이 말한 기간 가운데 그 정의의 이름에 없는 "
        f"것이 참조에 적혀 있지 않습니다: {each}. 이 일로 고칠 곳은 그 참조뿐입니다. 질문이 그 "
        "기간의 것만 두고 그 계산을 묻는 것이면(그 기간에 시작한 것의 비율, 그 기간의 것 중의 "
        "비율) id는 그대로 두고 그 참조의 filters에 그 기간을 날짜 컬럼의 시작과 끝으로 적으세요: "
        "그 정의의 모든 수에 함께 걸립니다. 질문이 정의의 기간을 다시 말한 것이면(정의가 이미 그 "
        "기간의 것을 셈) 고칠 것이 없으니 이 스펙을 그대로 다시 쓰세요."
    )


def _made_repair(rates: Sequence[OneSided]) -> str:
    """Of those the spec makes itself: by what the other of the two counts, the three questions they
    may be and what to write for each."""
    each = ", ".join(
        f"'{r.label}'({_quoted(r.periods)} 기간이 없는 수: '{r.without}')" for r in rates
    )
    return (
        "다음 측정은 두 수로 만드는데, 질문이 말한 기간이 한 수에만 있고 다른 수는 모든 날짜의 "
        f"행을 셉니다: {each}. 이 일로 고칠 곳은 그 다른 수의 filters뿐이니, 기간이 있는 수와 "
        "나머지는 이 스펙에 쓴 그대로 두세요. 질문이 그 다른 수를 무엇이라고 하는지 다시 읽고 "
        "맞는 것을 고릅니다. (1) 같은 기간의 것이면(그 기간의 것 중 어떤 조건에 맞는 것의 비율) "
        "그 수의 filters에 같은 기간을 적습니다. (2) 다른 기간의 것이면(더 긴 기간의 것 중 그 "
        "기간의 비율, 앞 기간과 견준 증감이나 차이) 그 수의 filters에 그 다른 기간을 적습니다. "
        "(3) 질문이 그 수에는 기간을 말하지 않으면(전체, 또는 어떤 조건에 맞는 것 전체 중 그 "
        "기간의 비중) 고칠 것이 없으니 이 스펙을 그대로 다시 쓰세요."
    )


# How the first of the two is written alone: by the id of a metric the catalog divides, it is
# divided again.
_NUMERATOR = "분자는 나누기 전의 수로 적습니다(카탈로그가 나누는 지표의 id를 쓰면 또 나뉩니다)."


def _over_repair(rates: Sequence[OneSided]) -> str:
    """Of a metric over another: a period of both is every figure's, or is said of each of the two
    written apart. Over all there are, a share is written as it is and a rate as the two."""
    each = ", ".join(
        f"'{r.label}'({_quoted(r.periods)} 기간이 없는 분모: '{r.without}')" for r in rates
    )
    share = all(r.kind == "share" for r in rates)
    of_all = (
        "(전체 중 그 기간의 비중) 고칠 것이 없으니 이 스펙을 그대로 다시 쓰세요."
        if share
        else "(전체 하나당 그 기간의 값) 분자와 분모를 각각 측정으로 적고 분자의 filters에만 그 "
        "기간을 적은 뒤 derive의 ratio로 나누세요."
    )
    return (
        "다음 측정은 지표를 지표로 나눈 값인데, 측정의 filters는 나뉘는 수(분자)에만 걸려 분모는 "
        f"그 기간이 아닌 행도 셉니다: {each}. 질문이 분모를 무엇이라고 하는지 다시 읽고 맞는 것을 "
        "고릅니다. (1) 분모도 그 기간의 것이고 모든 측정이 한 기간이면 그 기간을 filters에서 빼고 "
        "period나 period_relative에 적습니다. (2) 분모도 그 기간의 것인데 측정마다 기간이 다르면 "
        "분자와 분모를 각각 측정으로 적고 둘 다의 filters에 그 기간을 적은 뒤 derive의 ratio로 "
        f"나누세요. {_NUMERATOR} (3) 분모가 모든 날짜의 것이면{of_all}"
    )


def _each_its_own(spec: QuerySpec) -> bool:
    """Whether the periods of a spec, if it has any, are its figures' own: none is said of all."""
    of_all = spec.period or spec.period_relative or (spec.over is not None and spec.over.period)
    return spec.answerable and not spec.parts and not of_all


def _figures(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None, asked: Sequence[str]
) -> tuple[_Dates, dict[int, _Dates]]:
    """The dates that keep every row a spec counts, and those of each of its figures counted from
    rows, by its place (of one counted again over groups, of the figures within)."""
    shared, columns, beside = _shared(spec), _columns(snapshot), _beside(question, asked)
    whole = _dates(snapshot, columns, shared, spec.used_terms, None, beside)
    whole.dated = whole.dated or _in_time(spec)
    return whole, {
        place: _dates(snapshot, columns, [*shared, m], m.used_terms, m, beside)
        for place, m in enumerate((spec.over or spec).measures)
        if m.derive is None
    }


def _shared(spec: QuerySpec) -> list[Any]:
    """What a spec says of the rows of every figure it counts from rows."""
    inner = spec.over
    shared: list[Any] = [value for name, value in spec if name not in ("measures", "over")]
    if inner is not None:
        # What the outer question keeps of the rows counted within it, and its other parts.
        shared += [spec.measures, *(value for name, value in inner if name != "measures")]
    return shared


@dataclass(frozen=True)
class _Over:
    """A figure that is a metric over another: the dates of its own conditions, which the plan
    counts the first by alone, and those with every row's; the other metric and the dates it is
    counted by, every row's; and whether the question divides a thing by all of it."""

    own: _Dates
    above: _Dates
    below: MetricKnowledge
    under: _Dates
    share: bool


def _over(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None, asked: Sequence[str]
) -> dict[int, _Over]:
    """The figures of a spec that are a metric over another, by their places. What the catalog says
    of the first (its conditions, its name) is of the metric it publishes, and not said here."""
    shared, columns, beside = _shared(spec), _columns(snapshot), _beside(question, asked)
    found: dict[int, _Over] = {}
    for place, m in enumerate((spec.over or spec).measures):
        if (two := _divided_by(snapshot, m)) is None:
            continue
        below, share = two
        counted = Measure(label=m.label, metric=below.id)
        own, above = (
            _dates(snapshot, columns, [*of_all, m], m.used_terms, None, beside)
            for of_all in ((), shared)
        )
        found[place] = _Over(
            own,
            above,
            below,
            _dates(snapshot, columns, shared, spec.used_terms, counted, beside),
            share,
        )
    return found


def _divided_by(snapshot: KnowledgeSnapshot, m: Measure) -> tuple[MetricKnowledge, bool] | None:
    """The metric a figure is divided by, the question's or its own metric's, and whether the
    question divides so what that one counts too: a share of it."""
    metrics = {k.id: k for k in snapshot.metrics}
    of = metrics.get(m.metric or "")
    below = metrics.get(m.divide_by or (of.divide_by if of is not None else None) or "")
    if below is None:
        return None
    counted = (
        (m.table, m.aggregation, m.column)
        if of is None
        else (of.table, of.aggregation, of.target_column)
    )
    same = counted == (below.table, below.aggregation, below.target_column)
    return below, bool(m.divide_by) and same


def _beside(question: str | None, asked: Sequence[str]) -> Callable[[str], bool]:
    """Whether a question names a value beside the periods `asked` of it, not in their words."""
    return lambda value: (
        question is not None
        and _names(question, value)
        and not any(_names(q, value) or _names(value, q) for q in asked)
    )


def _columns(snapshot: KnowledgeSnapshot) -> dict[tuple[str, str], ColumnKnowledge]:
    return {(t.id, c.name): c for t in snapshot.tables for c in t.columns}


def _own_days(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, figure: Measure
) -> list[tuple[str, str, str]]:
    """The label of each date a figure's own conditions and its question's keep days of, with those
    days (days_by_date)."""
    columns = _columns(snapshot)
    return [
        (columns[place].label or columns[place].name, *days)
        for place, days in days_by_date(snapshot, spec, figure).items()
        if days is not None and any(days)
    ]


def days_by_date(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, figure: Measure
) -> dict[_Place, tuple[str, str] | None]:
    """The first and the last day a figure's own conditions and its question's keep of each date,
    and the hour where one is written ("" where nothing bounds it), of dates of its own rows: None
    of a date whose days are listed one by one."""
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
    return {
        place: None
        if place in listed
        else (
            _at(max(kept.first, default=None), kept.starts, "00:00" if kept.stops else ""),
            _at(min(kept.last, default=None), kept.stops, "24:00" if kept.starts else ""),
        )
        for place, kept in ends.items()
    }


def _at(day: date | None, hours: dict[date, str], otherwise: str) -> str:
    """A day as it is said, with the hour its condition writes (`otherwise` where none does)."""
    return f"{day} {hours.get(day, otherwise)}".strip() if day is not None else ""


def _said(first: str, last: str) -> Note | str:
    """Days by their ends, both counted; a day alone by itself."""
    if first == last:
        return first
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


def _in_month(text: str, day: date) -> bool:
    """Whether a text names a day's month: by a word that begins its name ("March", "Sept")."""
    name = f"{day:%B}".casefold()
    return any(name.startswith(word) for word in _MONTH_WORD.findall(text.casefold()))


def _months_named(text: str) -> set[int]:
    """The numbers of the months a text names in English ("March", "Sept")."""
    return {month for month in range(1, 13) if _in_month(text, date(2000, month, 1))}


def _spelled(text: str, days: Iterable[date]) -> bool:
    """Whether a text writes some of these days, each with its month by name, and no other day ("by
    March 31", "from May 1 to June 30"): every number of it is one of theirs, or their year's. The
    first and the last day of a month are said by its month elsewhere (_numbers_said)."""
    named = [day for day in days if _in_month(text, day)]
    said, numbers = _numbers_typed(text), {day.day for day in named}
    years = {n for day in named for n in (day.year, day.year % 100)}
    return bool(said & numbers) and said <= numbers | years


def says_day(text: str, first: date) -> bool:
    """Whether a text says, by the calendar, a time that begins on the day `first`, or one that
    ends the day before: by its year where it is of whole years, by its quarter or its month (and
    its year) where it is of those, else by the day itself. Every number of the text is one it is
    said by: "since 2026" begins no time in March."""
    said = _numbers_typed(text)
    for day, begins, ends in ((first, first, None), (first - _DAY, None, first - _DAY)):
        years = {day.year, day.year % 100}
        of_month = day.month in said or _in_month(text, day)
        if _whole(begins, ends, 12) and said and said <= years:
            # (A month of it by name is another time: "March 2026".)
            return not any(_says(text, name) for name in calendar.month_name[1:])
        quarter = (day.month - 1) // 3 + 1
        if _whole(begins, ends, 3) and quarter in said and said <= years | {quarter}:
            return True
        if _whole(begins, ends, 1) and of_month and said and said <= years | {day.month}:
            return True
        if of_month and day.day in said and said <= years | {day.month, day.day}:
            return True
    return False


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
    """The numbers a text writes, and those of the months it names."""
    return {int(n) for n in _NUMBER.findall(text)} | _months_named(text)


def _numbers_said(quote: str) -> set[int]:
    """The numbers a period's words say it by: those typed in them, and a month's where they name
    it and type no more than a year ("March 2026"). A day typed with its month by name is read as
    the day it is (_spelled)."""
    typed = _numbers_typed(quote)
    by_year = all(_YEAR.fullmatch(str(n)) for n in typed)
    return typed | (_months_named(quote) if by_year else set())


def _numbers_typed(quote: str) -> set[int]:
    """The numbers typed in a period's words: a month or a day typed as it is kept ("202603",
    "20260630") by its year, its month and its day."""
    found: set[int] = set()
    for number in _NUMBER.findall(quote):
        written = _written(number, None) if len(number) > len("2026") else None
        if written is None:
            found.add(int(number))
            continue
        first, last = written
        found |= {first.year, first.month} | ({first.day} if first == last else set())
    return found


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


def _numbered(first: date, last: date) -> bool:
    """Whether a time is one the calendar has a number for: a day, a month, three of them, or
    quarters, halves and years."""
    months = 12 * (last.year - first.year) + last.month - first.month + 1
    return first == last or (
        _whole(first, last, 1) and (months in (1, 3) or _whole(first, last, 3))
    )


def _written_by(day: date) -> set[int]:
    """The numbers of a day's date but its year's, and that of its quarter."""
    return {day.month, day.day, (day.month - 1) // 3 + 1}


def _numbers(first: date | None, last: date | None) -> set[int]:
    """The numbers a time from `first` to `last` is said by, one of them without the other: the
    years of its ends; of no whole years, their months, the quarters it is whole ones of, and the
    week it is (one that begins on a Sunday, by the week of its Monday); of no whole months, their
    days. A day a quarter begins or ends on is said by the quarter too ("at the end of Q2")."""
    days = [d for d in (first, last) if d is not None]
    found = {n for d in days for n in (d.year, d.year % 100)}
    if _whole(first, last, 12):
        return found
    found |= {(d.month - 1) // n + 1 for n in (1, 3) if _whole(first, last, n) for d in days}
    if _whole(first, last, 1):
        return found
    if first is not None and last is not None and (last - first).days == 6:
        found |= {first.isocalendar().week, last.isocalendar().week}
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
    beside: Callable[[str], bool],
) -> _Dates:
    """What the dates of a figure's own conditions and of the question's keep its rows by; of no
    figure, the rows a question lists. A value the question names `beside` its periods ("the 2025
    edition", "the second sale") has a name's numbers, and none of a period's."""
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
            if beside(value):
                found.named.add(value)
                continue
            # A month or a week kept in a column of its own, or so many days in one of days.
            if column is None or column.role != "identifier":
                found.numbers |= _numbers_in(value)
            if not _amount(column) and not _dated(column):
                # A year among letters, by its last two digits too ("FY25").
                years = {int(year) for year in _YEAR_WITHIN.findall(value)}
                found.dated = found.dated or bool(years)
                found.numbers |= {year % 100 for year in years}
                if not _numbers_in(value):
                    found.words.add(value)
    for place, kept in (*ends.items(), *_months_of_years(conditions, columns, beside)):
        found.dated = True
        _count(found, kept)
        found.times[place] = found.times.get(place, frozenset()) | _times(kept)
    # Rows kept apart have ends of their own, and no end of another's closes one of them: "ordered
    # in the first half, and not since July" begins one on July 1 and ends the other on June 30
    # (2026-12-27: each such question was sent back, and refused as it was written again).
    for apart in _apart(parts):
        own: dict[tuple[str, str], _Ends] = defaultdict(_Ends)
        for part in _within(apart):
            if isinstance(part, Condition) and part.op in _FROM | _TO:
                _keep(own, part, columns.get((part.table, part.column)))
        for kept in own.values():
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


def _apart(parts: Iterable[Any]) -> Iterator[BaseModel]:
    """What keeps rows apart from the others a figure reads: the rows a thing has in a table, or
    has none of, each of several alternatives, or of what no row is, and those of one label."""
    for part in (p for given in parts for p in _within(given)):
        if isinstance(part, RowsIn | LabelBranch):
            yield part
        elif isinstance(part, ConditionTree):
            yield from (*part.any_of, *part.none_of)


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
    conditions: Iterable[Condition],
    columns: dict[tuple[str, str], ColumnKnowledge],
    beside: Callable[[str], bool],
) -> Iterator[tuple[_Place, _Ends]]:
    """The days of the months of each year where each is a number in a column of its own of one
    table ("year in (2025, 2026) and month in (4, 5, 6)"), of months one after another. Which
    column of small numbers has the months is not said: any may, but one of what the question
    names `beside` its periods ("region 3")."""
    years: dict[str, set[int]] = defaultdict(set)
    months: dict[tuple[str, str], set[int]] = {}
    for c in conditions:
        column = columns.get((c.table, c.column))
        values = [value.strip() for value in _values(c)]
        if _amount(column):
            continue
        if c.op in ("=", "in") and all(_YEAR.fullmatch(value) for value in values):
            years[c.table] |= {int(value) for value in values}
        elif all(_MONTH_NUMBER.fullmatch(value) for value in values) and not all(
            beside(value) for value in values
        ):
            numbers = [int(value) for value in values]
            kept = {n for n in range(1, 13) if _compared(n, c.op, numbers)}
            months[c.table, c.column] = kept & months.get((c.table, c.column), kept)
    for place, kept in months.items():
        if not kept or kept != set(range(min(kept), max(kept) + 1)):
            continue
        for year in years[place[0]]:
            last = calendar.monthrange(year, max(kept))[1]
            yield place, _Ends({date(year, min(kept), 1)}, {date(year, max(kept), last)})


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


def _till_now(kept: _Ends) -> bool:
    """Whether one column's ends run till the day asked: open, or by a last day no earlier than
    the one before it (of this year, to its end)."""
    now = asked_day()
    return now is not None and all(last >= now - _DAY for last in kept.last)


def _times(kept: _Ends) -> frozenset[_Time]:
    """The times one column keeps rows of, but for one that has another in it: to the last day
    there is, where they run till now or their end is open, from the first where that is."""
    firsts = kept.first or {date.min}
    lasts = kept.last if kept.last and not _till_now(kept) else {date.max}
    times = {(first, last) for first in firsts for last in lasts if first <= last}
    return frozenset(
        (first, kept.starts.get(first, ""), last, kept.stops.get(last, ""))
        for first, last in times
        if not any((first, last) != (a, b) and first <= a and b <= last for a, b in times)
    )


def _count(found: _Dates, kept: _Ends) -> None:
    """The numbers and the times of one column's ends. An end by itself is said by its own day or
    by the one beside it ("after 1992", from 1993-01-01). But for rows that end before a day:
    before 2026-04-01 is every row there was till then, and no month of March; and for a year's
    first or last day, which its year says, and no month. Those may be the period yet (`alone`)."""
    found.days |= kept.first | kept.last
    for clock in (*kept.starts.values(), *kept.stops.values()):
        hour, minute = map(int, clock.split(":"))
        found.numbers |= {hour, hour % 12 or 12, minute} - {0}
    if _till_now(kept):
        found.since |= kept.first
    if kept.first and kept.last:
        for first, last in ((a, b) for a in kept.first for b in kept.last if a <= b):
            found.numbers |= _numbers(first, last)
            found.spans.append((first, last))
        return
    for day in kept.first:
        found.numbers |= _numbers(day, None) | _numbers(None, day - _DAY)
        found.ends |= {day, day - _DAY}
        if _whole(day, None, 12):
            found.alone[day, "from"] = _written_by(day) | _written_by(day - _DAY)
    for day in kept.last:
        found.numbers |= _numbers(day + _DAY, None)
        found.ends.add(day + _DAY)
        said = _numbers(None, day)
        if _whole(None, day, 12):
            found.alone[day, "till"] = said | _written_by(day) | _written_by(day + _DAY)
        elif day in kept.before:
            found.alone[day, "till"] = said
        if day not in kept.before:
            found.numbers |= said
            found.ends.add(day)


def _names_a_date(term: BaseModel, columns: dict[tuple[str, str], ColumnKnowledge]) -> bool:
    """Whether what a term means reads a column of dates."""
    return any(
        _dated(columns.get((getattr(part, "table", None) or "", getattr(part, name, None) or "")))
        for part in _within(term)
        for name in ("column", "time_column")
    )
