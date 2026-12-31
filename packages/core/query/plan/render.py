"""render: what an answer says about how it was computed, derived from the plan's nodes
(query-compiler.md, I12), and the plan explained for a person and for the web.

The head of an answer says the days it was counted over (always, when there is a
period), how far the data covers them, and the clock a relative period was found by.
The notes say what each node that changed the count did. Nothing is said beside the SQL
by hand: a note comes from the node that made it so.
"""

import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from itertools import takewhile
from typing import Any, Literal

from core.knowledge.row_identity import row_identity_of
from core.knowledge.sql import coverage
from core.query.notes import Note, note
from core.query.plan.any_row import told_by_thing
from core.query.plan.bound import (
    BoundApplied,
    BoundArithmetic,
    BoundCase,
    BoundChosen,
    BoundColumn,
    BoundComing,
    BoundCompared,
    BoundCondition,
    BoundDay,
    BoundElapsed,
    BoundExpression,
    BoundFigure,
    BoundHaving,
    BoundInside,
    BoundLabels,
    BoundMapped,
    BoundMeasure,
    BoundMoment,
    BoundNumber,
    BoundOnce,
    BoundOneRow,
    BoundPeriod,
    BoundPredicate,
    BoundRounded,
    BoundRowsIn,
    BoundRule,
    BoundSpec,
    BoundSquareRoot,
    BoundTable,
    BoundThingRows,
    BoundTopShare,
    BoundTree,
    FigureOperand,
    OneOf,
    OwnRule,
    ParentRule,
    TimedMeasure,
    TimelessMeasure,
    keeps_its_own,
)
from core.query.plan.check import conditions_of, keeps_null, readings
from core.query.plan.date_parts import read_as
from core.query.plan.days_said import dates_said
from core.query.plan.expression import (
    columns_of,
    compared_in,
    condition_columns,
    divides,
    expression_one_rows,
    functions_of,
    mapped_of,
    one_rows_in,
    predicates_in,
    time_by_day,
)
from core.query.plan.nodes import (
    Aggregate,
    AnyInPeriod,
    Beside,
    Combine,
    Compared,
    Derive,
    Each,
    Elapsed,
    EveryPartition,
    FigureCondition,
    Filter,
    Funnel,
    Gaps,
    GrainKey,
    InnerRows,
    InPeriod,
    InRanges,
    InWindow,
    JoinN1,
    JoinPeriods,
    JoinThings,
    Keep,
    Labelled,
    Limit,
    Meet,
    MembershipRows,
    MembershipTotals,
    Nearby,
    Observed,
    Part,
    PartitionWindow,
    Pick,
    Pin,
    Plan,
    PointAt,
    Project,
    Rank,
    Roster,
    RowMarks,
    Scan,
    SemiJoin,
    Sort,
    SortKey,
    TimedAgg,
    TimelessAgg,
    TimeSpine,
    Trim,
    Window,
    Within,
    own_scans,
    walk,
    walk_own,
)
from core.query.plan.periods import bucket_start, shifted_bucket
from core.query.plan.qualifying import counted_once
from core.query.plan.resolve_tables import _is_time, known_column
from core.query.spec import COUNTED_BY_DATE


def _table_label(column: BoundColumn) -> str:
    return column.table.label if 0 < len(column.table.label) <= 24 else column.table.name


def _column_label(column: BoundColumn) -> str:
    return f"{_table_label(column)}.{column.label}"


def _value(values: tuple[str, ...]) -> str:
    return ", ".join(values)


def _asked(period: BoundPeriod) -> Note | None:
    said = _asked_now(period)
    day = period.relative.from_day if period.relative is not None else None
    if said is None or day is None:
        return said
    # Definition table period.from_day: said from the stated day, not today.
    return note("relative.from_day", day=str(day.start), asked=said)


def _asked_now(period: BoundPeriod) -> Note | None:
    asked = period.relative
    if asked is None:
        return None
    if asked.relative in ("last_n_days", "last_n_months") and asked.n is not None:
        return note(f"relative.{asked.relative}", n=asked.n)
    if asked.relative == "named_range":
        return note(
            "relative.named_range",
            **asked.model_dump(include={"month", "day", "to_month", "to_day"}),
        )
    if asked.relative == "month_last_week" and asked.month is not None:
        return note("relative.month_last_week", month=asked.month)
    if asked.relative == "named" and asked.month is not None:
        if asked.day is None:
            return note("relative.named_month", month=asked.month)
        return note("relative.named_day", month=asked.month, day=asked.day)
    return note(f"relative.{asked.relative}")


def head_of(period: BoundPeriod) -> list[tuple[Note, bool]]:
    """The days counted, the data's coverage of them, and the clock: (note, of the basis).
    The question's own dates are the basis's (the answer's read says them); a relative
    period resolved ("지난달" as its days) is the reader's."""
    said: list[tuple[Note, bool]] = []
    days = {"start": str(period.start), "end": str(period.end)}
    asked = _asked(period)
    said.append(
        (note("period.relative", asked=asked, **days), False)
        if asked
        else (note("period.range", **days), True)
    )
    covered = coverage(period.start, period.end, period.covered_until, period.covered_from)
    if covered is not None:
        code, values = covered
        said.append((note(code, **values), False))
    return said


def _marked(rule: ParentRule) -> Iterator[tuple[BoundTable, list[OwnRule]]]:
    """(each table of an inherited rule that marks rows, its rules), as phase 1 names them."""
    own = [r for r in rule.rules if isinstance(r, OwnRule)]
    if own:
        yield rule.join.parent, own
    for r in rule.rules:
        if isinstance(r, ParentRule):
            yield from _marked(r)


def _daily(rule: ParentRule) -> Iterator[tuple[BoundTable, bool]]:
    """(each daily table an inherited rule reads, whether on the row's own day)."""
    parent = rule.join.parent
    if parent.role == "snapshot" and parent.partition_keys:
        yield parent, rule.join.aligned_on is not None
    for r in rule.rules:
        if isinstance(r, ParentRule):
            yield from _daily(r)


def inherited_notes(rule: ParentRule) -> list[Note]:
    """What an inherited rule is said by (phase 1's words): each marking table's rule, and
    the day each daily table was read on (the row's own, or its newest)."""
    said = [
        note(
            "rows.inherited",
            table=parent.label or parent.name,
            rule=", ".join(f"{r.column.label} = {r.value}" for r in own),
            table_id=parent.id,
        )
        for parent, own in _marked(rule)
    ]
    for parent, own_day in _daily(rule):
        named = parent.label or parent.name
        said.append(
            note("rows.inherited_row_day", table=named)
            if own_day
            else note("rows.inherited_day", table=named, day=str(parent.newest))
        )
    return said


@dataclass
class Said:
    """What the plan says, in two tiers. The head and the notes are the reader's: what
    changes how a number is read. The basis is how it was computed (the days, the
    partitions, how a date was read): said in the answer's read and the explain tree, not
    among its notes. A node that changes what is counted is said in one (I12)."""

    head: list[Note] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    basis: list[Note] = field(default_factory=list)
    # The nodes a note was derived from (I12).
    noted: set[int] = field(default_factory=set)

    def add(self, node: Part, n: Note, *, head: bool = False, basis: bool = False) -> None:
        self.noted.add(id(node))
        into = self.basis if basis else self.head if head else self.notes
        if n not in into:
            into.append(n)

    def from_rows(self, node: Part) -> None:
        """A node whose note is said from the answer's rows, from what the query counts and
        carries after them (snapshot_taken): said only when the rows hold it."""
        self.noted.add(id(node))


def _null_kept(said: Said, node: Part, p: BoundPredicate) -> None:
    if keeps_null(p):
        said.add(
            node,
            note(
                "filter.null_kept", column=_column_label(p.column), op=p.op, value=_value(p.values)
            ),
        )


def _unlisted_note(p: BoundPredicate) -> Note:
    """The kinds of registered things a table has no row of, each by its label where it has one."""
    known = known_column(p.column)
    labels = known.value_labels if known is not None else {}
    shown = [
        (label.display or label.meaning or v) if (label := labels.get(v)) is not None else v
        for v in p.values
    ]
    return note(
        "roster.unlisted",
        table=_table_label(p.column),
        column=p.column.label,
        left=", ".join(shown),
    )


def _in_words(c: BoundCondition) -> bool:
    """Whether a condition is said in words. A column's own is not: it is read back from the SQL and
    shown beside the answer (query/read.py), where one on a part of a date is no column's."""
    return not isinstance(c, BoundPredicate) or read_as(c.column) is not None


def _unmeasured(said: Said, node: Part, column: BoundColumn) -> None:
    if column.form == "iso_or_compact":
        # How the date was read, not how the number reads: the basis's. The knowledge
        # lacks the form; the analysis says so (knowledge.sql.date_form).
        said.add(node, note("date.form_unmeasured", column=_column_label(column)), basis=True)


def _followed_note(parent: str, one_of: OneOf) -> Note:
    """Which relationship was followed for several that reach one row of `parent`, and what
    says they do: the rows of those the analysis read that reach one, on its day. Rows added
    since are none of them. How many they are is not said where it is not told: a row may have
    reached none."""
    when, seen = note("same_rows.undated"), note("same_rows.uncounted")
    if one_of.read_on is not None:
        when = note("same_rows.on", day=str(one_of.read_on))
    if one_of.rows:
        seen = note("same_rows.counted", table=one_of.table, n=one_of.rows)
    return note(
        "join.same_rows", table=parent, relationship=one_of.relationship, when=when, seen=seen
    )


def _later(s: SemiJoin) -> Note | str:
    if s.later is not None:
        return note(f"later.{s.later.grain}", n=s.later.after)
    if s.span is not None:
        return note(
            "later.span",
            anchor=s.span.of.label,
            start=s.span.start_days,
            end=s.span.end_days,
        )
    return ""


def _read_elsewhere(s: SemiJoin, period: BoundPeriod | None) -> list[Note]:
    """How the other table's rows were read: in the question's period, every row, or its
    newest partition; every partition for a period on a date whose lag from them was
    never measured (as the counted table's says it); what the data does not hold yet of
    a period later or a range."""
    named = s.table.label or s.table.name
    filters = [n for n in walk(s.other) if isinstance(n, Filter)]
    said: list[Note] = []
    # Of days of its own that a condition says ("those with a receipt of 12 November"), it is not
    # every row of it that was read, whatever the period.
    dates = dates_said((c for f in filters for c in conditions_of(f)), s.table)
    ever = note("rows_in.naming_ever" if s.naming else "rows_in.ever", other=named)
    if dates:
        ever = note(
            "rows_in.own_days", other=named, dates=", ".join(x.label or x.name for x in dates)
        )
    if s.period is not None:
        # Read in days of their own: said by rows_in.own_period (_own_days).
        pass
    elif s.later is not None or s.span is not None:
        # Read on each subject's own days (a period later, a range of days): said by its
        # window (presence.*, later.*), and where the data ends before it, rows_in.partial;
        # never "every row whatever the period" (a D1 retention is such a window).
        pass
    elif any(
        isinstance(f.predicate, EveryPartition) and f.predicate.reason == "elsewhere"
        for f in filters
    ):
        if period is not None or s.table.day_key is not None:
            said.append(ever)
    elif period is not None and not s.days_said:
        dated = any(isinstance(f.predicate, InPeriod | PartitionWindow) for f in filters)
        if dated:
            said.append(
                note("rows_in.within", other=named, start=str(period.start), end=str(period.end))
            )
        else:
            # Its rows have no date, or it has one and they are asked of every day.
            has_dates = any(_is_time(c) for c in s.table.knowledge.columns)
            said.append(ever if has_dates else note("rows_in.undated", other=named))
    else:
        pins = [f.predicate for f in filters if isinstance(f.predicate, Pin)]
        if pins and s.table.day_key is None:
            latest = ", ".join(f"{c.name}={v}" for c, v in pins[0].values)
            said.append(note("rows_in.latest", other=named, latest=latest))
        elif s.days_said:
            said.append(ever)
    if any(
        isinstance(f.predicate, EveryPartition) and f.predicate.reason == "lag_unmeasured"
        for f in filters
    ):
        said.append(note("period.lag_unmeasured", table=named))
    newest = s.table.newest
    if s.later is not None and period is not None and newest is not None:
        grain = s.later.grain
        last = shifted_bucket(bucket_start(period.end, grain), grain, s.later.after + 1)
        last = last - timedelta(days=1)
        if newest < last and s.use == "condition":
            # Of each thing's bucket of days, not of who came back in the one after.
            first = shifted_bucket(bucket_start(period.start, grain), grain, s.later.after)
            days = {"start": str(first), "end": str(last), "newest": str(newest)}
            said.append(note("rows_in.period_partial", other=named, **days))
        elif newest < last:
            said.append(note("rows_in.partial", other=named, end=str(last), newest=str(newest)))
    if s.span is not None and newest is not None:
        said.append(
            note(
                "rows_in.range_partial",
                other=named,
                anchor=s.span.of.label,
                end=s.span.end_days,
                newest=str(newest),
            )
        )
    left_out = s.use == "breakdown" or (not s.present and s.use != "condition")
    if left_out and any(c.nullable for c in s.mine):
        said.append(
            note(
                "rows_in.no_subject",
                column=", ".join(_column_label(c) for c in s.mine),
                other=named,
            )
        )
    return said


def _point_phrase(said: Said, p: PointAt) -> Note:
    """How the answer says a date of each row: its column, or the one picked among the
    subject's rows of another table."""
    if p.picked is None:
        return note("point.column", column=_column_label(p.column))
    picked = p.picked
    said.noted.add(id(picked))
    for n in walk(picked.other):
        # The rows picked among are every row of that table, said by the phrase.
        if (
            isinstance(n, Filter)
            and n.scope in ("partition", "row")
            and not isinstance(n.predicate, BoundPredicate)
        ):
            said.noted.add(id(n))
    subject = picked.subject.label or picked.subject.name
    return note(
        f"point.{picked.pick}",
        whose=note("whose.each", subject=subject),
        table=picked.table.label or picked.table.name,
        column=_column_label(picked.column),
    )


def _window_phrase(said: Said, w: InWindow) -> Note:
    anchor = _point_phrase(said, w.anchor)
    low, high = w.start_days, w.end_days
    if high == 0:
        span = note("span.before", anchor=anchor, low=-low)
    elif high < 0:
        span = note("span.before_range", anchor=anchor, low=-low, high=-high)
    elif low == 0:
        span = note("span.within", anchor=anchor, high=high)
    else:
        span = note("span.range", anchor=anchor, low=low, high=high)
    return note("window.phrase", column=_column_label(w.column), span=span)


def _between_phrase(said: Said, e: Elapsed) -> Note:
    start, end = _point_phrase(said, e.start), _point_phrase(said, e.end)
    return note("between", start=start, end=end, unit=note(f"unit.{e.unit}"))


# What a formula says by its place ([1]) and the notes after it in words.
type Apart = BoundCase | BoundElapsed | BoundRounded


def formula_text(e: BoundExpression, top: bool = True, cases: list[Apart] | None = None) -> str:
    """Definition table measure.expression as the answer says it: the columns by their
    labels, the numbers as written, a mapped column by its label (its numbers said apart),
    a case (expression.case), a time between two moments (expression.elapsed) and a number
    brought to a multiple of a unit (expression.rounded) by its place among `cases` ([1], said
    apart in words), or, of no such list (the explain tree), inline."""
    if isinstance(e, BoundColumn):
        return _column_label(e)
    if isinstance(e, BoundNumber):
        return format(e.value, "f")
    if isinstance(e, BoundMapped):
        return _column_label(e.column)
    if isinstance(e, BoundCase | BoundElapsed | BoundRounded) and cases is not None:
        cases.append(e)
        return f"[{len(cases)}]"
    if isinstance(e, BoundElapsed):
        whole = "whole " if e.whole and e.unit not in COUNTED_BY_DATE else ""
        return f"{whole}{e.unit}s({_moment_text(e.start)} -> {_moment_text(e.end)})"
    if isinstance(e, BoundCase):
        branches = [f"{_condition_text(c)} -> {formula_text(x)}" for c, x in e.branches]
        otherwise = formula_text(e.otherwise) if e.otherwise is not None else "null"
        return f"case({'; '.join([*branches, f'else {otherwise}'])})"
    if isinstance(e, BoundSquareRoot):
        return f"sqrt({formula_text(e.value, True, cases)})"
    if isinstance(e, BoundApplied):
        return f"{e.name}({', '.join(formula_text(x, True, cases) for x in e.numbers())})"
    if isinstance(e, BoundRounded):
        return f"round_{e.way}({formula_text(e.value)}, {format(e.unit, 'f')})"
    assert isinstance(e, BoundArithmetic)
    left, right = formula_text(e.left, False, cases), formula_text(e.right, False, cases)
    text = f"{left} {e.op} {right}"
    return text if top else f"({text})"


def _moment_text(m: BoundMoment) -> str:
    """A moment of the row as the explain tree writes it."""
    if isinstance(m, BoundColumn):
        return _column_label(m)
    if isinstance(m, BoundDay):
        return str(m.day)
    return f"{m.kind}({', '.join(_moment_text(x) for x in m.among)})"


def _moment_said(m: BoundMoment) -> Note | str:
    """A moment of the row in the reader's words (definition table expression.elapsed)."""
    if not isinstance(m, BoundChosen):
        return _moment_text(m)
    each = [_moment_said(x) for x in m.among]
    listed = each[-1]
    for first in reversed(each[:-1]):
        listed = note("condition.next", first=first, rest=listed)
    return note(f"moment.{m.kind}", moments=listed)


def figures_text(e: FigureOperand, labels: Mapping[str, str], top: bool = True) -> str:
    """Definition table derive.formula as the answer says it: each figure by its label."""
    if isinstance(e, BoundFigure):
        return labels.get(f"m{e.measure}", f"m{e.measure}")
    if isinstance(e, BoundNumber):
        return format(e.value, "f")
    left, right = (figures_text(x, labels, False) for x in (e.left, e.right))
    return f"{left} {e.op} {right}" if top else f"({left} {e.op} {right})"


def _condition_text(c: BoundCondition) -> str:
    """A condition on the row as the explain tree writes it."""
    if isinstance(c, BoundPredicate):
        return _predicate(c)
    if isinstance(c, BoundCompared):
        return f"{formula_text(c.left)} {c.op} {formula_text(c.right)}"
    if isinstance(c, BoundOneRow):
        order = ", ".join(f"{_column_label(x)} {'asc' if up else 'desc'}" for x, up in c.order)
        among = f" of {_group_text('all_of', [_condition_text(x) for x in c.among])}"
        each = ", ".join(map(_column_label, c.each))
        which = f"any row per {each}" if c.every else f"the first row per {each} by {order}"
        of_none = ", or any where there is none" if c.or_has_none else ""
        return f"{which}{among if c.among else ''}{of_none}"
    if isinstance(c, BoundThingRows):
        return f"[{c.rows.source}]"  # what JoinThings reads, said there
    return _group_text(c.kind, [_condition_text(x) for x in c.items])


def _group_text(kind: str, inner: list[str]) -> str:
    if kind == "none_of":
        return f"not ({' or '.join(inner)})"
    joined = f" {'and' if kind == 'all_of' else 'or'} ".join(inner)
    return f"({joined})"


def condition_said(
    c: BoundCondition, top: bool = True, cases: list[Apart] | None = None
) -> Note | str:
    """A condition on the row in the reader's words (definition table cond.tree): a
    column's as written, numbers compared as their formulas, a group its conditions joined
    by and, or, or none of them."""
    if isinstance(c, BoundPredicate):
        value = c.code_set.id if c.code_set is not None else _value(c.values)
        return f"{_column_label(c.column)} {c.op} {value}".strip()
    if isinstance(c, BoundCompared):
        left, right = formula_text(c.left, cases=cases), formula_text(c.right, cases=cases)
        return f"{left} {c.op} {right}"
    if isinstance(c, BoundOneRow):
        if not c.every:
            return _one_row_said(c, cases)
        # Picked last: that a row can be its thing's. (That each is counted once: _once_notes.)
        of_a_thing: list[Note | str] = [f"{_column_label(x)} is not null" for x in c.each]
        among = [condition_said(x, False, cases) for x in c.among]
        return _group_said("all_of", of_a_thing + among, top)
    if isinstance(c, BoundThingRows):
        return _thing_said(c.rows, cases)
    return _group_said(c.kind, [condition_said(x, False, cases) for x in c.items], top)


def _one_row_said(c: BoundOneRow, cases: list[Apart] | None) -> Note:
    """The one row kept of each thing (definition table cond.one_row): its first order's value the
    latest (or the earliest) of the thing's rows, of those its conditions hold on."""
    by, least = c.order[0]
    first: Note = note(
        "point.earliest" if least else "point.latest",
        whose=note("whose.each", subject=", ".join(x.label for x in c.each)),
        table=c.table.label or c.table.name,
        column=by.label,
    )
    if c.among:
        among = _group_said("all_of", [condition_said(x, False, cases) for x in c.among], True)
        first = note("having.of_rows", condition=among, figure=first)
    return note("having.made", left=_column_label(by), op="=", right=first)


# A count that does not compare so compares so.
_ELSE = {"=": "!=", "!=": "=", ">": "<=", ">=": "<", "<": ">=", "<=": ">"}


def _thing_said(r: BoundRowsIn, cases: list[Apart] | None) -> Note:
    """What the thing a row is of has elsewhere (definition table cond.thing_rows): of which of its
    rows there, all or those of one bucket of its days, how many or what they come to."""
    h, turned = r.having, False
    figure: Note | str = note("having.count")
    op, value = (">=", "1") if r.present else ("=", "0")
    if h is not None:
        figure, op, value = _coming_phrase(h, cases), h.op, f"{h.value:g}"
        counts = isinstance(h, BoundComing) and h.made is None and h.figures[0].agg in _COUNTS
        if not r.present:
            op, turned = (_ELSE[op], False) if counts else (op, True)
    if kept := [condition_said(c, False, cases) for c in (*r.filters, *(c for _, c in r.kept))]:
        figure = note("having.of_rows", figure=figure, condition=_group_said("all_of", kept, True))
    of_days: Note | str = ""
    if r.later is not None and r.later.after:
        of_days = note(f"thing.later_{r.later.grain}", n=r.later.after)
    elif r.later is not None:
        of_days = note(f"thing.same_{r.later.grain}")
    if r.naming:
        column = ", ".join(c.label or c.name for c in r.theirs)
        table = r.other.label or r.other.name
        said_of = f"thing.naming{_of_its_own(r.mine, r.other)}"
        return note(said_of, column=column, other=table, figure=figure, op=op, value=value)
    said = note(
        "thing.comes_to",
        subject=r.subject.label or r.subject.name,
        when=of_days,
        other=r.other.label or r.other.name,
        figure=figure,
        op=op,
        value=value,
    )
    return note("condition.not", condition=said) if turned else said


_COUNTS = ("count", "count_distinct")


def _figure_said(c: FigureCondition, labels: dict[str, str]) -> Note | str:
    """A condition of a group's figures in the reader's words (measure.labels)."""
    if isinstance(c, Compared):
        other = labels.get(c.other, c.other) if c.other else f"{c.value:g}"
        return f"{labels.get(c.measure, c.measure)} {c.op} {other}"
    return _group_said(c.kind, [_figure_said(x, labels) for x in c.items], True)


def _group_said(
    kind: Literal["all_of", "any_of", "none_of"], items: list[Note | str], top: bool
) -> Note | str:
    code = "condition.and" if kind == "all_of" else "condition.or"
    joined = items[-1]
    for first in reversed(items[:-1]):
        joined = note(code, left=first, right=joined)
    if kind == "none_of":
        inner = note("condition.group", condition=joined) if len(items) > 1 else joined
        return note("condition.not", condition=inner)
    return joined if top or len(items) == 1 else note("condition.group", condition=joined)


def _branches_said(branches: list[tuple[Note | str, Note | str]], otherwise: Note) -> Note:
    """Ordered branches in the reader's words: each condition and its value, then what is
    left (`otherwise`)."""
    said = otherwise
    for condition, value in reversed(branches):
        branch = note("condition.then", condition=condition, value=value)
        said = note("condition.next", first=branch, rest=said)
    return said


def _quoted(label: str) -> str:
    return f"'{label}'"


def _labels_said(branches: list[tuple[Note | str, str]], otherwise: str | None) -> Note:
    rest = (
        note("condition.otherwise", value=_quoted(otherwise))
        if otherwise is not None
        else note("condition.no_label")
    )
    return _branches_said([(c, _quoted(label)) for c, label in branches], rest)


def _negates(c: BoundCondition) -> bool:
    """Whether a condition holds a none_of anywhere (a NULL row in it: filter.tree_null), of a
    value: a row of no thing is no complement's of the row kept of each, nor of what the thing has
    elsewhere (cond.one_row, cond.thing_rows)."""
    if isinstance(c, BoundTree):
        of_values = c.kind == "none_of" and any(_of_a_value(x) for x in c.items)
        return of_values or any(_negates(x) for x in c.items)
    return False


def _of_a_value(c: BoundCondition) -> bool:
    if isinstance(c, BoundTree):
        return any(_of_a_value(x) for x in c.items)
    return not isinstance(c, BoundOneRow | BoundThingRows)


def _tree_notes(
    said: Said, node: Part, c: BoundCondition, measure: str | None, other: str | None = None
) -> None:
    """A tree, numbers compared, the one row kept of each thing, or a part of a date compared, of
    the question's rows, of a figure's own or of the rows of an `other` table (cond.tree): said in
    words, and where a row of no value falls; each column's condition keeping NULL rows said as one
    alone is."""
    cases: list[Apart] = []
    condition = condition_said(c, cases=cases)
    if other is not None:
        said.add(node, note("rows_in.conditions", other=other, conditions=condition))
    elif measure is None:
        said.add(node, note("filter.tree", condition=condition))
    else:
        said.add(node, note("measure.filter_tree", measure=measure, condition=condition))
    _kept_notes(said, node, c, measure, cases)


def _kept_notes(
    said: Said, node: Part, c: BoundCondition, measure: str | None, cases: list[Apart]
) -> None:
    """Which rows a condition said in words keeps that its words alone do not say, and the cases
    its words name."""
    if _negates(c):
        said.add(node, note("filter.tree_null"))
    _by_day(said, node, [c])
    _cases_notes(said, node, measure, cases)
    for p in predicates_in(c):
        _null_kept(said, node, p)


def _by_day(said: Said, node: Part, conditions: Iterable[BoundCondition]) -> None:
    """A time compared with a day (cond.columns), read as its day: said once of a pair."""
    pairs = [time_by_day(x) for c in conditions for x in compared_in(c)]
    for time, day in dict.fromkeys(p for p in pairs if p is not None):
        said.add(
            node,
            note("condition.by_day", time=_column_label(time), day=_column_label(day)),
        )


def _row_labels_notes(said: Said, k: GrainKey) -> None:
    """A breakdown by labels (dim.labels): each label's condition, in order."""
    assert k.labels is not None
    cases: list[Apart] = []
    branches = [(condition_said(c, cases=cases), label) for c, label in k.labels.branches]
    chosen = _labels_said(branches, k.labels.otherwise)
    said.add(k, note("groups.labels", dimension=k.label, branches=chosen))
    if any(_negates(c) for c, _ in k.labels.branches):
        said.add(k, note("filter.tree_null"))
    _by_day(said, k, [c for c, _ in k.labels.branches])
    _cases_notes(said, k, k.label, cases)
    for c, _ in k.labels.branches:
        for p in predicates_in(c):
            _null_kept(said, k, p)


def _cases_notes(said: Said, node: Part, label: str | None, cases: list[Apart]) -> None:
    """Each case a formula said by its place ([1], formula_text) holds, said apart in words:
    its branches in order, then what is left (expression.case; filter.case of the question's
    conditions, no figure's); each time between two moments: from which, to which, in what;
    and each number rounded: of what, which way, to what. A number said may hold one of its
    own, said after."""
    k = 0
    while k < len(cases):
        case = cases[k]
        k += 1
        if isinstance(case, BoundElapsed):
            start, end = _moment_said(case.start), _moment_said(case.end)
            between = note("between", start=start, end=end, unit=note(f"unit.{case.unit}"))
            if label is None:
                said.add(node, note("filter.elapsed", elapsed=f"[{k}]", between=between))
            else:
                elapsed = note(
                    "expression.elapsed", measure=label, elapsed=f"[{k}]", between=between
                )
                said.add(node, elapsed)
            continue
        if isinstance(case, BoundRounded):
            of, unit = formula_text(case.value, cases=cases), format(case.unit, "f")
            place, way = f"[{k}]", note(f"round.{case.way}")
            if label is None:
                said.add(node, note("filter.rounded", rounded=place, of=of, unit=unit, way=way))
            else:
                said.add(
                    node,
                    note(
                        "expression.rounded",
                        measure=label,
                        rounded=place,
                        of=of,
                        unit=unit,
                        way=way,
                    ),
                )
            continue
        rest = (
            note("condition.otherwise", value=formula_text(case.otherwise, cases=cases))
            if case.otherwise is not None
            else note("condition.no_value")
        )
        branches: list[tuple[Note | str, Note | str]] = [
            (condition_said(c, cases=cases), formula_text(x, cases=cases)) for c, x in case.branches
        ]
        chosen = _branches_said(branches, rest)
        if label is None:
            said.add(node, note("filter.case", case=f"[{k}]", branches=chosen))
        else:
            said.add(node, note("expression.case", measure=label, case=f"[{k}]", branches=chosen))
        if any(_negates(c) for c, _ in case.branches):
            said.add(node, note("filter.tree_null"))
        _by_day(said, node, [c for c, _ in case.branches])


def _expression_notes(said: Said, n: TimedAgg | TimelessAgg, e: BoundExpression) -> None:
    label = n.measure.label
    cases: list[Apart] = []
    formula = formula_text(e, cases=cases)
    said.add(n, note("measure.expression", measure=label, formula=formula))
    _cases_notes(said, n, label, cases)
    if n.measure.count_all_inputs:
        said.add(n, note("ratio.expression_all_rows", measure=label))
    for m in dict.fromkeys(mapped_of(e)):
        numbers = ", ".join(f"{value} = {format(number, 'f')}" for value, number in m.numbers)
        column = _column_label(m.column)
        if m.otherwise is None:
            said.add(
                n, note("expression.mapped_unlisted", measure=label, column=column, numbers=numbers)
            )
        else:
            otherwise = format(m.otherwise, "f")
            said.add(
                n,
                note(
                    "expression.mapped",
                    measure=label,
                    column=column,
                    numbers=numbers,
                    otherwise=otherwise,
                ),
            )
    if divides(e):
        said.add(n, note("expression.divided", measure=label))
    for f in functions_of(e):
        said.add(n, note("expression.undefined", measure=label, function=f.name))


def _things_phrase(once: BoundOnce, column: BoundColumn | None) -> Note:
    """How many things the rows are of (cond.one_row, of no order): of the count of a column's
    values, those that hold one."""
    things = note("having.count_distinct", column=", ".join(map(_column_label, once.each)))
    if column is None:
        return things
    held = f"{_column_label(column)} is not null"
    return note("having.of_rows", figure=things, condition=held)


def _figure_phrase(h: BoundHaving) -> Note:
    if h.once is not None:
        return _things_phrase(h.once, h.column)
    if h.column is None:
        # Their number, the one figure of no column (resolve_fields: rows_in.having_column).
        return note("having.count")
    return note(f"having.{h.agg}", column=_column_label(h.column))


def _rows_figure(m: TimelessMeasure, cases: list[Apart] | None) -> Note:
    """One figure of a subject's rows (definition table rows_in.made): what it is of, and the
    rows it counts. What a number of the row holds that has words of its own is among `cases`."""
    figure = note(f"having.{m.agg}")
    if m.once is not None:
        figure = _things_phrase(m.once, m.target)
    elif m.expression is not None:
        figure = note(f"having.{m.agg}", column=formula_text(m.expression, False, cases))
    elif m.target is not None:
        figure = note(f"having.{m.agg}", column=_column_label(m.target))
    if not m.filters:
        return figure
    kept = _group_said("all_of", [condition_said(c, False, cases) for c in m.filters], True)
    return note("having.of_rows", figure=figure, condition=kept)


def _coming_phrase(h: BoundHaving | BoundComing, cases: list[Apart] | None) -> Note | str:
    """What each subject's rows come to: one aggregate, or the number made of several."""
    if isinstance(h, BoundHaving):
        return _figure_phrase(h)
    figures = [_rows_figure(m, cases) for m in h.figures]

    def said(e: FigureOperand, top: bool) -> Note | str:
        if isinstance(e, BoundFigure):
            return figures[e.measure]
        if isinstance(e, BoundNumber):
            return format(e.value, "f")
        made = note("having.made", left=said(e.left, False), op=e.op, right=said(e.right, False))
        return made if top else note("condition.group", condition=made)

    return said(h.made or BoundFigure(0), True)


def _own_days(s: SemiJoin, period: BoundPeriod | None) -> list[Note]:
    """Definition table rows_in.period: the days of their own the other rows are read in, by which
    of several dates where the question's `period` is of another, and what the data does not hold
    of them yet."""
    if s.period is None or (on := s.period.column) is None:
        return []
    named, newest = s.table.label or s.table.name, s.table.newest
    days = {"start": str(s.period.start), "end": str(s.period.end)}
    said = [note("rows_in.own_period", other=named, **days)]
    asked = period.column if period is not None else None
    of_another = asked is None or (asked.table.id, asked.name) != (on.table.id, on.name)
    if of_another and len(_own_dates(s.table)) > 1:
        said.append(note("measure.period_on", measure=named, column=on.label))
    if newest is not None and newest < s.period.end:
        said.append(note("rows_in.period_partial", other=named, newest=str(newest), **days))
    return said


def _population_notes(s: SemiJoin, cases: list[Apart], period: BoundPeriod | None) -> list[Note]:
    """Definition table rows_in.period and rows_in.having: whom the population is, in its own words:
    the other rows' conditions, their own days, what each subject's rows come to."""
    named = s.table.label or s.table.name
    said: list[Note] = []
    conditions = [
        f"{_column_label(n.predicate.column)} {n.predicate.op} "
        + (n.predicate.code_set.id if n.predicate.code_set else _value(n.predicate.values))
        for n in walk(s.other)
        if isinstance(n, Filter) and isinstance(n.predicate, BoundPredicate)
    ]
    if conditions:
        said.append(note("rows_in.conditions", other=named, conditions=", ".join(conditions)))
    said += _own_days(s, period)
    if s.having is not None:
        h = s.having
        said.append(
            note(
                "rows_in.having",
                other=named,
                figure=_coming_phrase(h, cases),
                op=h.op,
                value=f"{h.value:g}",
            )
        )
    return said


def _of_its_own(mine: tuple[BoundColumn, ...], other: BoundTable) -> str:
    """How a code says of what a row's being named by another is asked (definition table
    rows_in.naming): of the counted row, one of that table's own, or of the one it belongs to."""
    return "" if mine[0].table.id == other.id else "_of"


def _naming_note(s: SemiJoin, table: str) -> Note:
    """Which rows are counted by whether another row of their table names them, or the row of it
    each belongs to (definition table rows_in.naming), and by which column of it."""
    by = {"table": table, "column": ", ".join(c.label or c.name for c in s.theirs)}
    of = _of_its_own(s.mine, s.table)
    if s.use == "breakdown":
        return note(f"groups.named{of}", label=s.label, **by)
    code = f"named{of}" if s.present else f"unnamed{of}"
    if s.use == "measure":
        return note(f"presence.{code}", measure=s.label, **by)
    return note(f"rows_in.{code}", **by)


def _elsewhere_notes(said: Said, node: Part, s: SemiJoin, period: BoundPeriod | None) -> None:
    """What a rows_in said, derived from its SemiJoin, and of the nodes of its other rows'
    reading (their partitions and period, said by it)."""
    named = s.table.label or s.table.name
    subject = s.subject.label or s.subject.name
    if s.naming:
        said.add(node, _naming_note(s, named))
    elif s.use == "rows":
        code = "membership.has" if s.present else "membership.lacks"
        said.add(node, note(code, other=named, subject=subject, later=_later(s)))
    elif s.use == "measure":
        code = "presence.has" if s.present else "presence.lacks"
        said.add(node, note(code, measure=s.label, other=named, later=_later(s)))
    else:
        said.add(node, note("groups.elsewhere", label=s.label, other=named))
    cases: list[Apart] = []
    apart = s.period is not None or s.having is not None
    for told in _population_notes(s, cases, period) if apart else []:
        said.add(node, told)
    _cases_notes(said, node, None, cases)
    for n in reversed(list(walk_own(s.other))):
        for c in conditions_of(n):
            if c is s.naming:
                continue  # said by what the rows are: another row's
            if not isinstance(c, BoundPredicate) or (_in_words(c) and not apart):
                _tree_notes(said, node, c, None, named)
    followed = [_followed_note(subject, one_of) for one_of in s.followed]
    for told in [*_read_elsewhere(s, period), *followed]:
        said.add(node, told)
    for n in walk(s.other):
        if (
            isinstance(n, Filter)
            and n.scope in ("partition", "row")
            and not isinstance(n.predicate, BoundPredicate)
        ):
            said.noted.add(id(n))


def _things_notes(said: Said, n: JoinThings, plan: Plan, period: BoundPeriod | None) -> None:
    """What the conditions on a row's thing say beside their words (_thing_said): how its rows
    elsewhere were read, and, where one keeps the rows it fails of (a complement, a label), which
    rows it is not known of: those of no thing, or of no day to find its days by."""
    failing = {
        x.rows.source
        for at in walk(plan)
        for c in conditions_of(at)
        for x in _failing(c, isinstance(at, GrainKey))
    }
    dated = {*_period_columns(plan)}
    said.noted.add(id(n))
    for s in n.rows:
        followed = [_followed_note(s.subject.label or s.subject.name, x) for x in s.followed]
        for told in [*_own_days(s, period), *_read_elsewhere(s, period), *followed]:
            said.add(n, told)
        own = [*s.mine]
        if s.later is not None and dated != {s.later.of}:
            own.append(s.later.of)  # else no row of the question is of no day
        for c in own if s.source <= failing else ():
            if c.nullable:
                there = s.table.label or s.table.name
                said.add(n, note("thing.unknown", column=_column_label(c), other=there))
        for kept in (c for x in walk_own(s.other) for c in conditions_of(x)):
            if not isinstance(kept, BoundPredicate):
                _kept_notes(said, n, kept, None, [])  # (its cases are the condition's)
        _quiet(said, s.other)


def _failing(c: BoundCondition, turned: bool) -> Iterator[BoundThingRows]:
    """What a condition asks of a row's thing whose failing keeps a row, or tells it apart."""
    if isinstance(c, BoundThingRows) and (turned or not c.rows.present):
        yield c
    elif isinstance(c, BoundTree):
        for x in c.items:
            yield from _failing(x, turned or c.kind == "none_of")


def _near_notes(said: Said, node: Part, p: Nearby) -> None:
    """What a Nearby says (plan/near.py): the rows near (none of) which other rows, within
    how far in a straight line; the other table's newest partition read; the rows of no
    place left out. Its other rows' reading is said by it."""
    other = p.table.label or p.table.name
    # In the order they were written: the plan holds the first nearest its rows.
    conditions = [
        f"{_column_label(n.predicate.column)} {n.predicate.op} {_value(n.predicate.values)}"
        for n in reversed(list(walk(p.other)))
        if isinstance(n, Filter) and isinstance(n.predicate, BoundPredicate)
    ]
    named = f"{other}({', '.join(conditions)})" if conditions else other
    code = "near.has" if p.present else "near.lacks"
    bound = "near.at_most" if p.inclusive else "near.less_than"
    found = [note(code, other=named, within=note(bound, metres=f"{p.within_m:g}"))]
    pins = [
        n.predicate for n in walk(p.other) if isinstance(n, Filter) and isinstance(n.predicate, Pin)
    ]
    if pins:
        latest = ", ".join(f"{c.name}={v}" for c, v in pins[0].values)
        found.append(note("rows_in.latest", other=other, latest=latest))
    lat, lng = p.mine
    rows = lat.table.label or lat.table.name
    found.append(note("near.no_place", rows=rows, lat=_column_label(lat), lng=_column_label(lng)))
    for told in found:
        said.add(node, told)
    _quiet(said, p.other)


def _during_notes(
    said: Said, node: Part, inside: BoundInside, whose: BoundTable, code: str
) -> None:
    """Definition table during: which rows were counted, inside whose periods, once or each."""
    periods = inside.start.table
    said.add(
        node,
        note(
            code,
            column=inside.own.label,
            whose=note("whose.same", subject=whose.label or whose.name),
            periods=periods.label or periods.name,
            start=inside.start.name,
            end=inside.end.name,
        ),
    )


def _quiet(said: Said, other: Plan) -> None:
    """The period rows' own reading (every partition) is said by the during note."""
    for n in walk(other):
        if (
            isinstance(n, Filter)
            and n.scope in ("partition", "row")
            and not isinstance(n.predicate, BoundPredicate)
        ):
            said.noted.add(id(n))


def _share_notes(said: Said, n: InnerRows, shares: BoundTopShare, spec: BoundSpec) -> None:
    """Definition table over.top_share: whose rows each ranked figure counts, by which inner figure,
    among which rows, cut where, ties broken how."""
    labels = _inner_labels(n)
    outer = {d.column.name: d.label for d in spec.dimensions}
    within: Note | str = (
        note("whose.each", subject=", ".join(outer[w] for w in shares.within))
        if shares.within
        else note("all")
    )
    percents = ", ".join(f"{p.normalize():f}" for p in shares.percents)
    order = ", ".join(labels[d] for d in shares.order)
    for r in shares.ranks:
        measures = ", ".join(m.label for m in spec.measures if m.index in r.measures)
        said.add(
            n,
            note(
                "over.top_share",
                measures=measures,
                within=within,
                by=labels[r.by],
                percents=percents,
                order=order,
            ),
        )


def _met_once(plan: Plan) -> set[int]:
    """The joins that can read a counted row twice where no figure follows how often it is read."""
    found: dict[bool, set[int]] = {True: set(), False: set()}
    for aggregate in (n for n in walk(plan) if isinstance(n, Aggregate)):
        figures = [m.measure for m in aggregate.measures]
        for n in walk_own(aggregate.input):
            if isinstance(n, JoinN1):
                found[counted_once(n.via, figures)].add(id(n))
    return found[True] - found[False]


def derive_notes(plan: Plan, spec: BoundSpec) -> Said:
    said = Said()
    table = (spec.inner or spec).tables[0]
    period = spec.period or (spec.inner.period if spec.inner else None)
    dimensions = {d.index: d for d in spec.dimensions}
    # A node of the inner query's (over) reads its breakdowns and figures, not the outer's.
    under = {id(x) for s in walk(plan) if isinstance(s, InnerRows) for x in walk(s.query)}
    inner_dimensions = {d.index: d for d in spec.inner.dimensions} if spec.inner else {}
    # A time bucket belongs to its Aggregate's figures. Across parts can count other
    # figures on another date, which this bucket says nothing about.
    grouped: dict[int, set[int]] = {}
    for aggregate in (n for n in walk(plan) if isinstance(n, Aggregate)):
        for key in aggregate.grain:
            grouped.setdefault(id(key), set()).update(m.measure.index for m in aggregate.measures)
    once = _met_once(plan)
    # The partitions and period of rows read elsewhere are said by the node reading them:
    # a rows_in or a picked date by its SemiJoin or Pick, the periods of a during (each
    # too) by its during note.
    elsewhere = {
        id(n)
        for s in walk(plan)
        if isinstance(s, SemiJoin | Pick | JoinPeriods | Nearby)
        for n in walk(s.other)
        if isinstance(n, Filter)
        and n.scope in ("partition", "row")
        and not isinstance(n.predicate, BoundPredicate)
    }
    # The dates of a parent's row the period is on for some figure (period.parent).
    theirs = {(c.table.id, c.name) for c in _period_columns(plan) if c.via}
    dates = _each_on(spec.inner or spec, period)
    for moved in (p.period for p in (spec.parts or (spec,))):
        if moved is not None and moved.shift is not None:
            # Definition table shift.period: the days a moved figure was counted over.
            said.add(plan, note(f"shift.{moved.shift}", start=str(moved.start), end=str(moved.end)))
    for n in reversed(list(walk(plan))):
        if isinstance(n, MembershipRows):
            said.add(n, note("membership.current"))
            said.add(n, note("membership.overlap"))
            continue
        if isinstance(n, Filter) and id(n) in elsewhere:
            continue
        if isinstance(n, Gaps):
            # The figure the gaps are of: the question's, or an inner query's (over).
            among = (*spec.measures, *(spec.inner.measures if spec.inner else ()))
            label = next(x.label for x in among if x.gap == n.gap)
            per = _column_label(n.gap.per)
            said.add(
                n, note("measure.gap", measure=label, per=per, unit=note(f"unit.{n.gap.unit}"))
            )
            if n.gap.per.nullable:
                said.add(n, note("measure.gap_no_subject", measure=label, per=per))
            for f in walk(n.input):
                if isinstance(f, Filter) and isinstance(f.predicate, EveryPartition):
                    said.noted.add(id(f))  # every partition, for the row before each
            for own in n.among:
                if isinstance(own, Part):  # said by the figure, of its own conditions
                    said.noted |= {id(x) for x in walk(own)}
            continue
        if isinstance(n, InnerRows) and spec.inner is not None:
            inner = spec.inner
            by: Note | str = ", ".join(d.label for d in inner.dimensions) or note("all")
            measures = ", ".join(m.label for m in inner.measures)
            said.add(n, note("over.twice", by=by, measures=measures))
            if inner.dimensions and inner.roster is None:
                # Whom the statistic over the inner rows counts (prefilter_keeps_groups):
                # every one of the things where they are asked so (roster.every).
                subjects = ", ".join(d.label for d in inner.dimensions)
                several = len(inner.measures) > 1 and all(map(keeps_its_own, inner.measures))
                code = "over.population_any" if several else "over.population"
                said.add(n, note(code, by=subjects, measures=measures))
            if n.shares is not None:
                _share_notes(said, n, n.shares, spec)
            _inner_cut_notes(said, n, inner)
            continue
        if isinstance(n, Filter) and isinstance(n.predicate, Nearby):
            _near_notes(said, n, n.predicate)
            continue
        if isinstance(n, Filter) and isinstance(n.predicate, SemiJoin):
            if n.predicate.inside is not None:
                _during_notes(said, n, n.predicate.inside, n.predicate.subject, "during.once")
                _quiet(said, n.predicate.other)
                continue
            _elsewhere_notes(said, n, n.predicate, period)
            continue
        if isinstance(n, JoinPeriods):
            _during_notes(said, n, n.inside, n.subject, "during.each")
            if keys := n.join.evidence.parent_repeats:
                parent = n.join.parent
                said.add(
                    n, note("join.parent_repeats", table=parent.label or parent.name, keys=keys)
                )
            _quiet(said, n.other)
            continue
        if isinstance(n, JoinThings):
            _things_notes(said, n, plan, period)
            continue
        if isinstance(n, Filter) and isinstance(n.predicate, InRanges):
            # The question reads only what the figures' partition ranges hold (§2.3).
            said.add(n, note("measure.partition_range"))
            continue
        if isinstance(n, Filter) and isinstance(n.predicate, InWindow):
            # A window not over yet for the latest rows counts what has passed of it.
            code = "window.rows_partial" if n.predicate.end_days > 0 else "window.rows"
            said.add(n, note(code, window=_window_phrase(said, n.predicate)))
            continue
        if isinstance(n, Filter) and any(at.endswith(".unlisted") for at in n.source):
            # Of the rows that register the things, not of those counted (roster.unlisted).
            assert isinstance(n.predicate, BoundPredicate)
            said.add(n, _unlisted_note(n.predicate))
            continue
        if isinstance(n, GrainKey) and n.unless is not None:
            # Definition table id.per_group: a name of this identifier's, empty on the other's rows.
            found = row_identity_of(n.unless.table.knowledge, n.unless.name)
            if found is not None:
                said.add(n, note("groups.other_identifier", label=n.label, other=found.instead))
        if isinstance(n, GrainKey) and n.presence is not None:
            _elsewhere_notes(said, n, n.presence, period)
            continue
        if isinstance(n, GrainKey) and n.labels is not None:
            _row_labels_notes(said, n)
            continue
        if isinstance(n, GrainKey) and n.grain is None and read_as(n.column) is not None:
            # A day of the week is a number: which day it is stands in the part's name.
            said.add(n, note("groups.date_part", dimension=n.label, column=_column_label(n.column)))
        if isinstance(n, TimedAgg | TimelessAgg):
            for s in n.presence:
                _elsewhere_notes(said, n, s, period)
            label = n.measure.label
            if n.window is not None:
                window = _window_phrase(said, n.window)
                said.add(n, note("measure.window", measure=label, window=window))
            if n.elapsed is not None:
                between = _between_phrase(said, n.elapsed)
                said.add(n, note("measure.between", measure=label, between=between))
            if n.measure.expression is not None:
                _expression_notes(said, n, n.measure.expression)
            if n.measure.whole:
                said.add(n, note("measure.when_missing", measure=label))
        if isinstance(n, Filter):
            p = n.predicate
            if n.scope == "rule":
                if isinstance(p, OwnRule | ParentRule):
                    _rule_notes(said, n, p, n.hidden)
            elif isinstance(p, Pin):
                latest = ", ".join(f"{c.name}={v}" for c, v in p.values)
                said.add(n, note("period.latest", latest=latest))
            elif isinstance(p, PartitionWindow):
                _window_notes(said, n, p)
                _counted_to(said, n, p)
            elif isinstance(p, EveryPartition):
                _counted_to(said, n, p)
                if p.reason == "series":
                    said.add(n, note("period.whole"))
                elif p.reason == "no_newest":
                    said.add(n, note("scan.no_newest", table=p.table.label or p.table.name))
                elif p.reason == "lag_unmeasured":
                    said.add(n, note("period.lag_unmeasured", table=p.table.label or p.table.name))
                else:
                    # The dates of this table the period is on (a part met beside it
                    # counts its own table on its own).
                    columns = sorted(
                        {
                            _column_label(t) if t.via else t.label
                            for t in _period_columns(plan)
                            if p.table.id == (t.via[0].child if t.via else t.table.id)
                        }
                    )
                    said.add(
                        n,
                        note(
                            "scan.all_partitions",
                            table=p.table.label or p.table.name,
                            column=", ".join(columns),
                            key=", ".join(p.table.partition_keys),
                        ),
                    )
            if isinstance(p, InPeriod | AnyInPeriod):
                assert period is not None
                for h, basis in head_of(period):
                    said.add(n, h, head=True, basis=basis)
                parts = [p] if isinstance(p, InPeriod) else list(p.parts)
                for part in parts:
                    _unmeasured(said, n, part.column)
                for each in dates:
                    said.add(n, each)
                if isinstance(p, InPeriod) and not dates:
                    _period_on(said, n, p.column, theirs, table)
            if isinstance(
                p, BoundPredicate | BoundCompared | BoundOneRow | BoundThingRows | BoundTree
            ):
                if isinstance(p, BoundOneRow) and p.or_has_none:
                    thing, by = p.each[0].label, condition_said(p)
                    said.add(n, note("one_row.graded", each=thing, condition=by))
                elif _in_words(p):
                    _tree_notes(said, n, p, None)
                elif isinstance(p, BoundPredicate):
                    _null_kept(said, n, p)
        elif isinstance(n, TimedAgg | TimelessAgg):
            m = n.measure
            for text in m.caveats:
                said.add(n, note("metric.caveat", metric=m.label, text=text))
            if m.divided_by is not None and m.divided_by.defined_on:
                named = ", ".join(c.label or c.name for c in m.divided_by.defined_on)
                said.add(n, note("ratio.defined_rows", measure=m.label, columns=named))
            for own in n.own:
                if _in_words(own):
                    _tree_notes(said, n, own, m.label)
                elif isinstance(own, BoundPredicate):
                    _null_kept(said, n, own)
            held = n.empty.of or m.table
            if n.empty.past_data is not None:
                named = held.label or held.name
                newest = str(n.empty.past_data)
                said.add(n, note("empty.after_newest", table=named, newest=newest))
            if n.empty.before_data is not None:
                named = held.label or held.name
                earliest = str(n.empty.before_data)
                said.add(n, note("empty.before_earliest", table=named, earliest=earliest))
            if isinstance(n, TimedAgg) and n.period is not None:
                said.add(n, note("measure.period_on", measure=m.label, column=n.time_dim.label))
            if isinstance(n, TimedAgg) and n.pick is not None:
                each = note("period.each_bucket") if n.pick.bucket else note("period.the_period")
                last = "period.snapshot_last_asked" if n.pick.kept else "period.snapshot_last"
                said.add(n, note(last, table=m.table.label or m.table.name, each=each))
        elif isinstance(n, GrainKey) and n.grain:
            _unmeasured(said, n, n.column)
            inside = id(n) in under and spec.inner is not None
            breakdowns = inner_dimensions if inside else dimensions
            asked = breakdowns[n.dimension].column
            if n.column.name != asked.name:
                counted = spec.inner if inside and spec.inner is not None else spec
                figures = [m.label for m in counted.measures if m.index in grouped.get(id(n), ())]
                said.add(
                    n,
                    note(
                        "measure.bucket_on",
                        measure=", ".join(figures),
                        dimension=breakdowns[n.dimension].label,
                        column=n.column.label,
                    ),
                )
        elif isinstance(n, Aggregate):
            for scan in own_scans(n):
                # Several of the snapshot's days added up, by the aggregate of its own
                # rows: one day adds nothing up, nor a breakdown day by day by its day.
                snap = scan.table
                several = isinstance(scan.days, Each) or (
                    isinstance(scan.days, Within) and scan.days.start < scan.days.end
                )
                summed = any(
                    m.measure.agg not in ("count", "count_distinct")
                    and m.measure.table.id == snap.id
                    for m in n.measures
                )
                daily = any(
                    k.grain == "day" and k.column.name == snap.day_key and not k.column.via
                    for k in n.grain
                )
                if snap.day_key and several and summed and not daily:
                    said.add(n, note("period.snapshot"))
        elif isinstance(n, TimeSpine):
            _spine_notes(said, n, spec)
        elif isinstance(n, JoinN1):
            for rule in n.rules:  # of the parent's rows, which one of a thing's is kept
                _rule_notes(said, n, rule, rule.hidden)
            parent = n.via[-1].parent
            named = parent.label or parent.name
            if (one_of := n.via[-1].evidence.one_of) is not None:
                # Several relationships reach the parent, the same row of it: said, not asked.
                said.add(n, _followed_note(named, one_of))
            if keys := n.via[-1].evidence.parent_repeats:
                # A near-unique parent: rows naming a repeated key are read twice, as counted.
                if id(n) in once:
                    said.noted.add(id(n))  # the figures are of the parent's rows, each met once
                else:
                    said.add(n, note("join.parent_repeats", table=named, keys=keys))
            if n.via[-1].on_newest:
                # Definition table join.snapshot_day: a daily snapshot not met on the row's own day.
                said.add(n, note("join.newest_day", table=named, day=str(parent.newest)))
        elif isinstance(n, Meet):
            for named, read, shared in n.axes:
                said.add(n, note("across.axis", a=named, b=read, n=shared))
            if len(n.tables) > 1:
                code = "across.met_along" if n.axis is not None else "across.met"
                breakdown: Note | str = ", ".join(n.breakdown) or note("all")
                said.add(n, note(code, tables=", ".join(n.tables), breakdown=breakdown))
            else:
                said.add(n, note("across.dates", table=n.tables[0] if n.tables else ""))
        elif isinstance(n, Rank):
            labels = _output_labels(plan)
            said.add(
                n,
                note(
                    "top.per_group",
                    dimension=dimensions[int(n.per.removeprefix("d"))].label,
                    measure=labels.get(n.by, n.by),
                    n=n.n,
                ),
            )
        elif isinstance(n, Beside):
            _beside_notes(said, n, spec)
        elif isinstance(n, Roster):
            [registered] = own_scans(n.every)
            named = registered.table.label or registered.table.name
            breakdowns = inner_dimensions if id(n) in under else dimensions
            by = ", ".join(dict.fromkeys(breakdowns[k.dimension].label for k in _keys_of(n)))
            code = "roster.every_blank" if n.blank else "roster.every"
            said.add(n, note(code, table=named, breakdown=by))
        elif isinstance(n, Derive):
            # An inner query's (over) places its own rows, by its own figures.
            _derived_notes(said, n, spec.inner if id(n) in under and spec.inner else spec)
        elif isinstance(n, Labelled):
            labels = _inner_labels(plan) if id(n) in under else _output_labels(plan)
            for g in n.labels:
                branches = [(_figure_said(c, labels), label) for c, label in g.branches]
                chosen = _labels_said(branches, g.otherwise)
                measure = labels.get(g.name, g.name)
                said.add(n, note("measure.labels", measure=measure, branches=chosen))
        elif isinstance(n, Keep):
            # An inner query's (over) compares its own figures, by their own labels.
            labels = _inner_labels(plan) if id(n) in under else _output_labels(plan)
            for c in n.compared:
                other = labels.get(c.other, c.other) if c.other else f"{c.value:g}"
                said.add(
                    n,
                    note(
                        "compare.kept",
                        measure=labels.get(c.measure, c.measure),
                        op=c.op,
                        other=other,
                    ),
                )
        elif isinstance(n, MembershipTotals):
            said.from_rows(n)
        elif isinstance(n, Funnel):
            tables = ", ".join(dict.fromkeys(t.table.label or t.table.name for t in n.tables))
            said.add(n, note("funnel.steps", tables=tables))
            timed = False
            for step in n.steps:
                by_day = step.time.type.lower().startswith("date")
                if by_day and timed:
                    said.add(n, note("funnel.same_day", step=step.label))
                timed = timed or not by_day
    _row_pick_notes(said, plan, spec)
    _once_notes(said, plan)
    _unordered_notes(said, plan)
    _one_cover(said, plan)
    _one_newest_day(said)
    return said


def _rule_notes(said: Said, node: Part, rule: BoundRule, hidden: bool) -> None:
    """The rows a table's rule leaves out, or that one the person may not see does."""
    if hidden:
        said.add(node, note("rows.hidden_rule"))
    elif isinstance(rule, OwnRule):
        said.add(
            node,
            note(
                "rows.excluded",
                column=rule.column.label,
                value=rule.value,
                table_id=rule.column.table.id,
                column_id=rule.column.name,
            ),
        )
    else:
        for told in inherited_notes(rule):
            said.add(node, told)


def _keys_of(roster: Roster) -> tuple[GrainKey, ...]:
    grouped = roster.every.input
    assert isinstance(grouped, Aggregate)
    return grouped.grain


def _row_pick_notes(said: Said, plan: Plan, spec: BoundSpec) -> None:
    """Definition table top.rows (D41): the cut picked rows of the counted table, its ties told
    apart by the key (else by every column it shows, rows alike in them one), in the
    ranking's direction; those alike in what the question orders them by after the figure
    too, where it does (order.asked), a key it orders by itself in that direction. Rows none of
    whose columns is read are all one, tied with none."""
    rows = spec.rows
    cut = next((n for n in walk(plan) if isinstance(n, Limit) and n.source), None)
    if rows is None or not rows.keys or cut is None or not isinstance(cut.input, Sort):
        return
    labels = {f"d{d.index}": d.label for d in spec.dimensions}
    shown = {**_output_labels(plan), **labels}
    order = cut.input.keys.keys
    first = next(i for i, k in enumerate(order) if k.output in {f"d{i}" for i in rows.keys})
    alike = ", ".join(shown.get(k.output, "") for k in order[:first])
    down = order[first].desc
    apart = [
        k.output
        for k in takewhile(lambda k: k.desc is down, order[first:])
        if k.output in {f"d{i}" for i in rows.keys}
    ]
    kind = "key" if rows.keyed else "columns"
    code = f"top.ties_{kind}" + ("" if down else "_low")
    table = rows.table.label or rows.table.name
    by = ", ".join(labels[o] for o in apart)
    said.add(cut, note(code, table=table, measure=alike, **{kind: by}))


def _once_notes(said: Said, plan: Plan) -> None:
    """Definition table cond.one_row, of no order: the figures that are of things, each counted
    once; where one can be of several groups, that they come to more than the whole."""
    found: dict[tuple[str, str], tuple[Part, dict[str, None]]] = {}
    for n in walk(plan):
        if isinstance(n, TimedAgg | TimelessAgg) and (once := n.measure.once) is not None:
            code = "one_row.once_per_group" if once.spread else "one_row.once"
            each = ", ".join(c.label for c in once.each)
            _, labels = found.setdefault((code, each), (n, {}))
            labels[n.measure.label.removesuffix("/")] = None  # a share's two figures, said once
    for (code, each), (node, labels) in found.items():
        said.add(node, note(code, measure=", ".join(labels), each=each))


def _unordered_notes(said: Said, plan: Plan) -> None:
    """Definition table cond.one_row: where nothing says which row of a thing is kept, that the
    one of the least key was, and what a figure, a breakdown or a condition reads of it that
    another row of the thing may say otherwise. A count of the rows themselves is the same
    whichever is kept: nothing is said of it."""
    found: dict[BoundOneRow, tuple[Part, dict[str, None]]] = {}
    read = [(nodes, _read_together(nodes)) for nodes in readings(plan)]
    for s in (n for n in walk(plan) if isinstance(n, SemiJoin)):
        read.append((list(walk_own(s.other)), iter([_read_of_others(s)])))
    for nodes, together in read:
        marks = {p: n for n in nodes if isinstance(n, RowMarks | JoinN1) for p in n.picks}
        for asked, columns in together if marks else ():
            for x in asked:
                if x.said or x.every:
                    continue
                left = [c for c in columns if not told_by_thing(x, c)]
                if left and x.mark() in marks:
                    _, named = found.setdefault(x.mark(), (marks[x.mark()], {}))
                    named.update(
                        (c.label if c.table.id == x.table.id else _column_label(c), None)
                        for c in left
                    )
    for x, (node, named) in found.items():
        said.add(
            node,
            note(
                "one_row.unordered",
                table=x.table.label or x.table.name,
                each=", ".join(c.label for c in x.each),
                key=", ".join(c.label for c, _ in x.order),
                columns=", ".join(named),
            ),
        )


type _Asked = tuple[list[BoundOneRow], list[BoundColumn]]


def _asked_of(
    conditions: Iterable[BoundCondition], numbers: Iterable[BoundExpression] = ()
) -> _Asked:
    """The rows kept one of each thing these ask, and every column they read but for those that
    say which row is kept."""
    conditions, numbers = list(conditions), list(numbers)
    asked = [x for c in conditions for x in one_rows_in(c)]
    asked += [x for e in numbers for x in expression_one_rows(e)]
    columns = Counter(x for c in conditions for x in condition_columns(c))
    columns.update(x for e in numbers for x in columns_of(e))
    columns.subtract(x for one in asked for x in condition_columns(one))
    return asked, [c for c, n in columns.items() if n > 0]


def _figure_asked(conditions: Iterable[BoundCondition], m: BoundMeasure) -> _Asked:
    asked, columns = _asked_of(conditions, [m.expression] if m.expression is not None else [])
    return asked, [*columns, *(c for c in (m.target, m.by) if c is not None)]


def _read_together(nodes: list[Part]) -> Iterator[_Asked]:
    """Of the rows a reading counts, the rows kept one of each thing that each of its figures asks,
    and the columns it is made of: its own, the breakdown's, and those of the conditions."""
    figures = [n for n in nodes if isinstance(n, TimedAgg | TimelessAgg)]
    others = [n for n in nodes if not isinstance(n, TimedAgg | TimelessAgg)]
    asked, columns = _asked_of(c for n in others for c in conditions_of(n))
    for n in others:
        if isinstance(n, GrainKey) and n.labels is None:
            columns += n.presence.mine if n.presence is not None else [n.column]
        elif isinstance(n, Filter) and isinstance(n.predicate, InPeriod):
            columns.append(n.predicate.column)
        elif isinstance(n, SemiJoin):
            columns += n.mine
    if not figures:
        yield asked, columns
    for f in figures:
        own, its = _figure_asked(f.own, f.measure)
        yield [*asked, *own], [*columns, *its]


def _read_of_others(s: SemiJoin) -> _Asked:
    """The same of the rows a subject has in another table: what they are kept by, what says whose
    they are and when, and what they come to."""
    asked, columns = _asked_of(c for n in walk_own(s.other) for c in conditions_of(n))
    columns += [*s.theirs, *(x.date for x in (s.later, s.span) if x is not None)]
    if s.period is not None and s.period.column is not None:
        columns.append(s.period.column)
    if isinstance(s.having, BoundComing):
        for m in s.having.figures:
            own, its = _figure_asked(m.filters, m)
            asked, columns = [*asked, *own], [*columns, *its]
    elif s.having is not None and s.having.column is not None:
        columns.append(s.having.column)
    return asked, columns


def _one_newest_day(said: Said) -> None:
    """A daily table read on its newest day, said once: an inherited rule's note of the
    same table and day says it of the conditions read there too."""
    ruled = {
        (n.params["table"], n.params["day"]) for n in said.notes if n.code == "rows.inherited_day"
    }
    said.notes = [
        n
        for n in said.notes
        if not (n.code == "join.newest_day" and (n.params["table"], n.params["day"]) in ruled)
    ]


def _one_cover(said: Said, plan: Plan) -> None:
    """The data's newest day before the period's end, said once: by the buckets after it
    (empty.after_newest) where the answer is along time, by the days its values are of
    (period.covered_until) where it is a total, a group's or the whole's. A table's newest
    day other than the period's is its own fact, kept. A period wholly after that day along
    time is said as no data (period.no_data), not again as its buckets after the newest
    day; one wholly before the first day likewise (period.no_data_before,
    empty.before_earliest); a total of it keeps both, the blank value said not to be 0."""
    along = any(
        isinstance(n, TimeSpine) or (isinstance(n, GrainKey) and n.grain) for n in walk(plan)
    )
    if along:
        nothing = {n.params["newest"] for n in said.head if n.code == "period.no_data"}
        before = {n.params["earliest"] for n in said.head if n.code == "period.no_data_before"}
        said.notes = [
            n
            for n in said.notes
            if not (n.code == "empty.after_newest" and n.params["newest"] in nothing)
            and not (n.code == "empty.before_earliest" and n.params["earliest"] in before)
        ]
    covered = [n for n in said.head if n.code == "period.covered_until"]
    newest = {n.params["newest"] for n in covered}
    after = [
        n for n in said.notes if n.code == "empty.after_newest" and n.params["newest"] in newest
    ]
    if not covered or not after:
        return  # one of them, or neither: said as it is
    if along:
        said.head = [n for n in said.head if n not in covered]
    else:
        said.notes = [n for n in said.notes if n not in after]


def _derived_notes(said: Said, n: Derive, spec: BoundSpec) -> None:
    """Definition table derive.rank: each place said with what it is among (every row, or
    those of one dimension alike), by which figure, in which direction, how its ties are
    placed (an ntile's split by the breakdown), and that a row of no value has none.
    derive.formula: each figure computed of others by a formula, said as it computes them."""
    figures = {
        **{f"m{m.index}": m.label for m in spec.measures},
        **{f"m{d.index}": d.label for d in spec.derived},
    }
    dimensions = {d.index: d.label for d in spec.dimensions}

    def dimension(name: str) -> str:
        # A dimension's key, or (definition table id.per_group) the kind of identifier its
        # value is, read beside it: both said by the dimension's own label.
        found = re.fullmatch(r"d(\d+)(?:_kind)?", name)
        return dimensions.get(int(found[1]), name) if found else name

    for f in n.figures:
        if f.formula is not None:
            formula = figures_text(f.formula, figures)
            said.add(n, note("measure.formula", measure=figures[f.name], formula=formula))
        if not f.places:
            continue
        among = (
            note("rank.each", dimension=dimension(f.within[0])) if f.within else note("rank.all")
        )
        split: dict[str, Note | str | int | float] = {}
        if f.buckets is not None:
            ties = ", ".join(dict.fromkeys(dimension(t) for t in f.ties))
            split = {"buckets": f.buckets, "ties": ties}
        said.add(
            n,
            note(
                f"rank.{f.op}",
                measure=figures.get(f.name, f.name),
                of=figures.get(f.of, f.of),
                among=among,
                order=note("rank.lowest" if f.lowest else "rank.highest"),
                **split,
            ),
        )


def _inner_labels(plan: Plan) -> dict[str, str]:
    """The labels of an inner query's outputs (over): its rows' columns."""
    for n in walk(plan):
        if isinstance(n, InnerRows):
            shown = n.shown
            assert isinstance(shown, Project)
            return {o.name: o.label for o in shown.outputs}
    return {}


def _beside_notes(said: Said, n: Beside, spec: BoundSpec) -> None:
    """Definition table measure.overall: each figure counted over every row of the question,
    or over each group of the dimensions it keeps, not each answer row's group."""
    for m in spec.measures:
        if m.overall is None or spec.output_of(m) not in n.figures:
            continue
        kept = [d.label for d in spec.dimensions if d.index in m.overall.keeps]
        if kept:
            said.add(n, note("measure.overall_within", measure=m.label, within=", ".join(kept)))
        else:
            said.add(n, note("measure.overall", measure=m.label))


def _inner_cut_notes(said: Said, n: InnerRows, inner: BoundSpec) -> None:
    """Definition table over.inner_cut: the first n subjects by an inner figure, ties broken by
    the subjects in order (always the same n)."""
    if not isinstance(n.query, Limit) or inner.top is None:
        return
    labels = _inner_labels(n)
    code = "over.inner_bottom" if inner.lowest else "over.inner_top"
    by = ", ".join(d.label for d in inner.dimensions)
    said.add(n, note(code, measure=labels.get(f"m{inner.ranked}", ""), n=inner.top, by=by))


def _output_labels(plan: Plan) -> dict[str, str]:
    """The labels of the answer's outputs (the root Project's)."""
    shown = next(n for n in walk(plan) if isinstance(n, Project))
    return {o.name: o.label for o in shown.outputs}


def _spine_notes(said: Said, spine: TimeSpine, spec: BoundSpec) -> None:
    """What a calendar changed of what is counted: the buckets read back before the
    question's (computation only), a snapshot's days without one, and the buckets after
    the data's newest day, empty and not 0."""
    if spine.read_back and spine.start is not None and spine.question_start is not None:
        read = [d.label for d in spec.derived if d.reads_back]
        said.add(
            spine,
            note(
                "period.read_back",
                measures=", ".join(read),
                start=str(spine.start),
                end=str(spine.question_start - timedelta(days=1)),
            ),
        )
    if spine.unmeasured:
        said.add(spine, note("period.spine_from_rows", tables=", ".join(spine.unmeasured)))
    for f in spine.figures:
        named = f.table.label or f.table.name
        if f.coverage.taken is not None:
            # The periods it was not taken in, counted and said from the rows.
            said.from_rows(spine)
        if f.coverage.until is not None:
            said.add(spine, note("empty.after_newest", table=named, newest=str(f.coverage.until)))
        if f.coverage.since is not None:
            said.add(
                spine, note("empty.before_earliest", table=named, earliest=str(f.coverage.since))
            )


def _signed(days: int) -> str:
    return f"+{days}" if days > 0 else str(days)


def _counted_to(said: Said, node: Part, p: PartitionWindow | EveryPartition) -> None:
    """Of the days a question's conditions say, those the data ends before (days.said): what was
    counted is said as of a period (head_of)."""
    if p.counted is not None:
        start, newest = map(str, p.counted)
        said.add(node, note("period.covered_until", start=start, newest=newest), head=True)


def _window_notes(said: Said, node: Part, p: PartitionWindow) -> None:
    """What the partitions read for a period on another date rest on: the measured lag
    (and that a row later than its window may be missed), or that it is not measured."""
    table = p.key.table.label or p.key.table.name
    # With no first day, or no last, from the first partition it has, or to its newest.
    start, end = p.start or p.key.table.earliest or "", p.end or p.key.table.newest or ""
    days = {"start": str(start), "end": str(end), "key": p.key.name, "table": table}
    if not p.dates:
        said.noted.add(id(node))  # the partitions of the conditions on the key, said as they are
    if p.late:
        # The period's last days may still change: the reader's (knowledge.sql.late_days).
        said.add(node, note("period.late_rows", table=table, n=p.late))
    for d in p.dates:
        if d.lag is None:
            said.add(node, note("scan.lag_unmeasured", column=d.column.label, **days))
            continue
        said.add(
            node,
            note(
                "scan.lag",
                column=d.column.label,
                low=_signed(d.lag.min_days),
                high=_signed(d.lag.max_days),
                first=d.lag.first,
                last=d.lag.last,
                rows=d.lag.rows,
                **days,
            ),
            basis=True,
        )


def _own_dates(table: BoundTable) -> list[str]:
    known = table.knowledge
    return [
        c.name
        for c in known.columns
        if (c.role == "time" or c.type.lower().startswith(("date", "timestamp")))
        and not c.partition_key
        and c.name not in known.temporal_partition_keys
    ]


def _period_on(
    said: Said, node: Part, date: BoundColumn, theirs: set[tuple[str, str]], table: BoundTable
) -> None:
    """The date every figure is counted on: that of the row each belongs to, named with its table
    (period.parent), by one name for the rows it is of too, met beside; else one of several the
    table has."""
    if (date.table.id, date.name) in theirs:
        said.add(node, note("period.on", column=_column_label(date)))
    elif len(_own_dates(table)) > 1:
        said.add(node, note("period.on", column=date.label))


def _each_on(spec: BoundSpec, period: BoundPeriod | None) -> list[Note]:
    """The date each figure is counted on, where figures of several tables or dates are counted on
    several (definition table across.time): of a period named on one of them, and where a table has
    others it could have been on. None where every figure is counted on one."""
    on: dict[tuple[str, str], list[tuple[BoundColumn, Note | str]]] = {}
    several = period is not None and period.column is not None
    for m in (m for part in spec.parts for m in part.measures):
        if not isinstance(m, TimedMeasure):
            continue
        whole = m.label.removesuffix("/")
        side = {"above": "ratio.numerator", "below": "ratio.denominator"}.get(m.name.split("_")[-1])
        named = note(side, measure=whole) if side is not None else whole
        on.setdefault((m.time.table.id, m.time.name), []).append((m.time, named))
        several = several or len(_own_dates(m.table)) > 1
    if period is None or len(on) < 2 or not several:
        return []
    alike = len({figures[0][0].label for figures in on.values()}) < len(on)
    return [
        note(
            "measure.period_on",
            measure=each,
            column=_column_label(date) if date.via or alike else date.label,
        )
        for figures in on.values()
        for date, each in figures
    ]


def _period_columns(plan: Plan) -> Iterator[BoundColumn]:
    """Every date a period of the plan is on: a filter's, each part's of a filter on any
    of several, a figure's own."""
    for n in walk(plan):
        if isinstance(n, Filter) and isinstance(n.predicate, InPeriod):
            yield n.predicate.column
        elif isinstance(n, Filter) and isinstance(n.predicate, AnyInPeriod):
            yield from (p.column for p in n.predicate.parts)
        elif isinstance(n, TimedAgg) and n.period is not None:
            yield n.period.column


# ======================================================================================
# explain
# ======================================================================================


def _column(c: BoundColumn) -> str:
    return f"{c.table.id}.{c.name}"


def _predicate(p: Any) -> str:
    if isinstance(p, BoundPredicate):
        # A code set is named by its id (its codes are the dictionary's on the row's day).
        value = p.code_set.id if p.code_set is not None else _value(p.values)
        return f"{_column(p.column)} {p.op} {value}".strip()
    if isinstance(p, BoundCompared | BoundOneRow | BoundThingRows | BoundTree):
        return _condition_text(p)
    if isinstance(p, InPeriod):
        return f"{_column(p.column)} in {p.start}~{p.end}"
    if isinstance(p, AnyInPeriod):
        return " or ".join(_predicate(x) for x in p.parts)
    if isinstance(p, Pin):
        return "newest " + ", ".join(f"{c.name}={v}" for c, v in p.values)
    if isinstance(p, EveryPartition):
        return f"every partition ({p.reason})"
    if isinstance(p, PartitionWindow):
        lags = ", ".join(
            f"{d.column.name} lag "
            + (
                f"{d.lag.min_days}~{d.lag.max_days} ({d.lag.first}~{d.lag.last})"
                if d.lag
                else "unmeasured"
            )
            for d in p.dates
        )
        days = f"{_column(p.key)} in {p.start or ''}~{p.end or ''}"
        return f"{days} for {lags}" if lags else days
    if isinstance(p, OwnRule):
        return f"not {_column(p.column)} = {p.value}"
    if isinstance(p, ParentRule):
        inner = " or ".join(_predicate(r).removeprefix("not ") for r in p.rules)
        return f"not a parent {p.join.parent.id} row with {inner}"
    if isinstance(p, InWindow):
        return (
            f"{_column(p.column)} in [{p.start_days}, {p.end_days}) days of {_point_text(p.anchor)}"
        )
    if isinstance(p, Nearby):
        whom = "near" if p.present else "near none of"
        bound = "<=" if p.inclusive else "<"
        said = [f"Nearby {whom} {p.table.id} rows, distance {bound} {p.within_m:g} m"]
        said += [
            _predicate(n.predicate)
            for n in walk(p.other)
            if isinstance(n, Filter) and isinstance(n.predicate, BoundPredicate)
        ]
        return "; ".join(said)
    asked = isinstance(p, SemiJoin) and p.use == "condition"
    if isinstance(p, SemiJoin) and (asked or p.period is not None or p.having is not None):
        # Definition table rows_in.period, rows_in.having: whom the population is.
        whom = "with" if p.present else "without"
        said = [f"SemiJoin {whom} {p.table.id} rows of the same {p.subject.id}"]
        said += [_predicate(c) for n in walk_own(p.other) for c in conditions_of(n)]
        if asked and p.later is not None:
            after = f"{p.later.after} {p.later.grain}s after {_column(p.later.of)}"
            said.append(f"{_column(p.later.date)} {after}")
        if p.period is not None and p.period.column is not None:
            said.append(f"{_column(p.period.column)} in {p.period.start}~{p.period.end}")
        if p.having is not None:
            said.append(f"{_coming_text(p.having)} {p.having.op} {p.having.value:g} per subject")
        return "; ".join(said)
    return type(p).__name__


def _coming_text(h: BoundHaving | BoundComing) -> str:
    if isinstance(h, BoundHaving):
        return f"{h.agg}({_target_text(h.column, h.once)})"
    figures = {}
    for i, m in enumerate(h.figures):
        of = _target_text(m.target, m.once)
        of = formula_text(m.expression) if m.expression is not None else of
        kept = f" where {_group_text('all_of', [_condition_text(c) for c in m.filters])}"
        figures[f"m{i}"] = f"{m.agg}({of}{kept if m.filters else ''})"
    return figures_text(h.made or BoundFigure(0), figures)


def _target_text(column: BoundColumn | None, once: BoundOnce | None) -> str:
    """What an aggregate is of: a column, the rows, or the things they are of, each once."""
    if once is None:
        return _column(column) if column is not None else "*"
    held = f" where {_column(column)} is not null" if column is not None else ""
    return f"distinct {', '.join(map(_column, once.each))}{held}"


def _labels_text(labels: BoundLabels) -> list[str]:
    said = [f"{_condition_text(c)} -> {label}" for c, label in labels.branches]
    return said + ([f"else {labels.otherwise}"] if labels.otherwise is not None else [])


def _figure_text(c: FigureCondition) -> str:
    if isinstance(c, Compared):
        return f"{c.measure} {c.op} {c.other if c.other else f'{c.value:g}'}"
    return _group_text(c.kind, [_figure_text(x) for x in c.items])


def _point_text(p: PointAt) -> str:
    if p.picked is None:
        return _column(p.column)
    return f"{p.picked.pick} {_column(p.picked.column)} of the same {p.picked.subject.id}"


def _days(d: Any) -> str:
    if isinstance(d, Within):
        return f"within {d.start}~{d.end}"
    return type(d).__name__.lower()


def _agg(m: TimedAgg | TimelessAgg) -> dict[str, Any]:
    measure = m.measure
    out: dict[str, Any] = {
        "name": m.name,
        "label": measure.label,
        "aggregation": measure.agg,
        "target": _target_text(measure.target, measure.once),
        "additivity": measure.additivity.kind,
        "source": sorted(m.source),
    }
    if measure.metric:
        out["metric"] = measure.metric
    if m.own:
        out["filters"] = [_predicate(p) for p in m.own]
    if m.window is not None:
        out["window"] = _predicate(m.window)
    if m.elapsed is not None:
        e = m.elapsed
        out["target"] = f"{e.unit}s from {_point_text(e.start)} to {_point_text(e.end)}"
    if measure.expression is not None:
        out["target"] = formula_text(measure.expression)
    if measure.whole:
        out["when_missing"] = "unknown"
    if isinstance(m, TimedAgg):
        out["time"] = _column(m.time_dim)
        if m.period:
            out["period"] = _predicate(m.period)
        if m.pick:
            out["day"] = f"last {m.pick.day.name} per {m.pick.bucket or 'period'}"
    if not m.shown:
        out["shown"] = False
    return out


def _key_text(k: SortKey) -> str:
    # A key by place among ranges or labels says them (dim.bins, dim.labels).
    among = f" among ({', '.join(k.among)})" if k.among else ""
    way = f"{'desc' if k.desc else 'asc'} nulls {'first' if k.nulls_first else 'last'}"
    return f"{k.output}{among} {way}{', as shown' if k.as_shown else ''}"


def describe(node: Part) -> dict[str, Any]:
    """The plan as the web draws it: each node, what it reads, why, and from which field."""
    out: dict[str, Any] = {"node": type(node).__name__, "source": sorted(node.source)}
    if isinstance(node, Scan):
        out.update(table=node.table.id, days=_days(node.days), reads=[node.table.id])
    elif isinstance(node, JoinN1):
        join = node.via[-1]
        out.update(
            table=join.parent.id,
            on=[f"{c} = {p}" for c, p in join.pairs],
            evidence={
                "coverage": join.evidence.coverage,
                "parent_unique": join.evidence.parent_unique,
                "beaten": list(join.evidence.beaten),
            },
            reads=[join.parent.id],
        )
        if join.aligned_on is not None:
            # Definition table join.snapshot_day: each row meets its own day's parent row.
            out["days"] = f"row's own: {join.aligned_on[0]} = {join.aligned_on[1]}"
        elif join.on_newest:
            out["days"] = "newest " + ", ".join(f"{k}={v}" for k, v in join.parent.latest)
        if node.picks:
            out["one_row"] = [_condition_text(p) for p in node.picks]
            out["rules"] = [_predicate(r) for r in node.rules if not r.hidden]
    elif isinstance(node, RowMarks):
        out["one_row"] = [_condition_text(p) for p in node.picks]
    elif isinstance(node, JoinThings):
        out["things"] = [f"[{', '.join(s.source)}] {_predicate(s)}" for s in node.rows]
    elif isinstance(node, MembershipRows):
        b = node.binding
        out.update(
            version=b.version,
            fact=_column(b.fact),
            entity=_column(b.entity),
            category=_column(b.category),
            bridge=b.bridge.id,
            fact_path=[join.id for join in b.entity.via],
            entity_join=b.entity_join.id,
            category_join=b.category_join.id,
            time_basis=b.time_basis,
            null_policy=b.null_policy,
            distinct_pairs=True,
            additivity="non_additive",
            lookups=[describe(lookup) for lookup in node.lookups],
            **(
                {"kept_categories": [_predicate(p) for _, p in b.categories]}
                if b.categories
                else {}
            ),
        )
    elif isinstance(node, MembershipTotals):
        carries = (
            "distinct and summed counts of the kept categories"
            if node.subset
            else "unclassified count"
        )
        out.update(category=node.category, measure=node.measure, carries=carries)
    elif isinstance(node, Filter):
        out.update(scope=node.scope, predicate=_predicate(node.predicate))
        if node.hidden:
            out["hidden"] = True
    elif isinstance(node, Aggregate):
        out.update(
            grain=[
                {
                    "name": k.name,
                    "column": _column(k.column),
                    **({"grain": k.grain} if k.grain else {}),
                    **({"labels": _labels_text(k.labels)} if k.labels is not None else {}),
                    "source": sorted(k.source),
                }
                for k in node.grain
            ],
            measures=[_agg(m) for m in node.measures],
        )
    elif isinstance(node, Project):
        out.update(
            outputs=[
                {
                    "name": o.name,
                    "label": o.label,
                    "type": o.sql_type,
                    "value": o.value
                    if isinstance(o.value, str)
                    else f"{o.value.above} / {o.value.below}",
                    # Shown rounded to so many decimals (definition table measure.decimals).
                    **({"decimals": o.decimals} if o.decimals is not None else {}),
                }
                for o in node.outputs
            ]
        )
    elif isinstance(node, Sort):
        out.update(
            keys=[_key_text(k) for k in node.keys.keys],
            **({"first": "the row read beyond those shown"} if node.beyond_first else {}),
        )
    elif isinstance(node, Limit):
        out.update(n=node.n, offset=node.offset)
    elif isinstance(node, TimeSpine):
        out.update(
            bucket=f"{node.grain}({node.axis})",
            buckets=f"{node.start or 'first'}~{node.end or 'last'}",
            groups=list(node.groups),
            empty=[_coverage(f) for f in node.figures],
        )
        if node.question_start:
            out["answer_from"] = str(node.question_start)
        if node.off:
            out["off"] = [f"{first}~{last}" for first, last in node.off]
        if node.days:
            out["days"] = [_condition_text(c) for c in node.days]
    elif isinstance(node, Window):
        out.update(
            figures=[
                f"{f.name}={f.op}({f.of}" + (f", {f.periods})" if f.periods else ")")
                for f in node.figures
            ]
        )
    elif isinstance(node, Trim):
        out.update(start=str(node.start) if node.start else "the rows' first")
    elif isinstance(node, Observed):
        out.update(rows="the buckets each group has rows in")
    elif isinstance(node, Derive):
        out.update(
            figures=[
                f"{f.name}={f.op}({f.of}"
                + (f", {f.other}" if f.other else "")
                + (f" {'asc' if f.lowest else 'desc'}" if f.places else "")
                + (f" within {', '.join(f.within)}" if f.within else "")
                + (f", {f.buckets} buckets, ties {', '.join(f.ties)}" if f.buckets else "")
                + ")"
                if f.formula is None
                else f"{f.name}={figures_text(f.formula, {})}"
                for f in node.figures
            ]
        )
    elif isinstance(node, Rank):
        out.update(
            by=f"{node.by} desc",
            per=node.per,
            n=node.n,
            **({"ties": [_key_text(k) for k in node.ties]} if node.ties else {}),
        )
    elif isinstance(node, InnerRows) and node.shares is not None:
        # Definition table over.top_share: each percent's rows, and whose top share each is in.
        shares = node.shares
        within = f" within {', '.join(shares.within)}" if shares.within else ""
        out.update(
            percents=f"{shares.tier} in "
            + ", ".join(f"{p.normalize():f}" for p in shares.percents),
            ranks=[
                f"{r.name}: {r.by} desc{within} of "
                + " and ".join([*(_predicate(c) for c in r.conditions), f"{r.by} > 0"])
                + f", ties {', '.join(shares.order)}, the first ceil(n * {shares.tier} / 100)"
                for r in shares.ranks
            ],
        )
    elif isinstance(node, Labelled):
        out.update(
            labels={
                g.name: [f"{_figure_text(c)} -> {label}" for c, label in g.branches]
                + ([f"else {g.otherwise}"] if g.otherwise is not None else [])
                for g in node.labels
            }
        )
    elif isinstance(node, Keep):
        out.update(
            compared=[
                f"{c.measure} {c.op} {c.other if c.other else f'{c.value:g}'}"
                for c in node.compared
            ]
        )
    elif isinstance(node, Meet):
        out.update(
            on=list(node.on),
            empty=[
                f"{f.name}: " + ("0" if f.adds else "NULL") + " where a part has no row"
                for f in node.figures
            ],
            ratios=[f"{r.name}={r.above} / {r.below}" for r in node.ratios],
        )
    elif isinstance(node, Roster):
        out.update(
            on=list(node.on),
            empty={f.name: "0" if f.adds and f.covered else "NULL" for f in node.figures},
        )
    elif isinstance(node, Beside):
        out.update(on=list(node.on) or "every row", figures=list(node.figures))
    if isinstance(node, Combine | Meet):
        out["parts"] = [describe(p) for p in node.parts]
    elif isinstance(node, Beside):
        out["parts"] = [describe(node.other)]
    elif isinstance(node, Roster):
        out["parts"] = [describe(node.every)]
    child = getattr(node, "input", None)
    if isinstance(child, Part):
        out["input"] = describe(child)
    return out


def _coverage(f: Any) -> str:
    what = "0" if f.adds else "NULL"
    if f.coverage.taken is not None:
        return f"{f.name}: {what} on a day taken, else NULL"
    if f.coverage.until is not None:
        return f"{f.name}: {what} up to {f.coverage.until}, else NULL"
    return f"{f.name}: {what}"


def explain_text(tree: dict[str, Any], depth: int = 0) -> str:
    skip = {"node", "input", "source", "parts"}
    details = []
    for key, value in tree.items():
        if key in skip or value in ([], {}, None):
            continue
        if key == "measures":
            value = "; ".join(
                f"{m['name']}={m['aggregation']}({m['target']})"
                + (f" by {m['time']}" if "time" in m else "")
                + (f" [{', '.join(m['filters'])}]" if "filters" in m else "")
                + (f" {m['period']}" if "period" in m else "")
                + (f" {m['day']}" if "day" in m else "")
                + (f" <- {', '.join(m['source'])}" if m["source"] else "")
                for m in value
            )
        elif key == "grain":
            value = "; ".join(
                f"{g['name']}="
                + (f"{g['grain']}({g['column']})" if "grain" in g else g["column"])
                + (f" <- {', '.join(g['source'])}" if g["source"] else "")
                for g in value
            )
        elif key == "outputs":
            value = ", ".join(
                f"{o['name']} {o['type']}" + (f" round {o['decimals']}" if "decimals" in o else "")
                for o in value
            )
        elif isinstance(value, list):
            value = ", ".join(map(str, value))
        details.append(f"{key}: {value}")
    source = f"  <- {', '.join(tree['source'])}" if tree.get("source") else ""
    node = str(tree["node"])
    line = "  " * depth + node + (" " + "; ".join(details) if details else "") + source
    below = [*tree.get("parts", []), *([tree["input"]] if tree.get("input") else [])]
    return "\n".join([line, *(explain_text(b, depth + 1) for b in below)])
