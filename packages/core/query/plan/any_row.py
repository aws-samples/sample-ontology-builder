"""The one row counted of a thing where nothing says which of its rows it is (definition table
cond.one_row, a condition of no order).

"The same ringing noted twice is one ringing": any of a thing's rows is as good as another, so
which one is kept may change no number. The one of the least key is kept before anything else is
asked of the rows. Where all that is asked of them besides says the same of every row that can be
the one (what says the thing, what they are picked among at one value, and what a relationship
reaches by those), that is the number. Where something else tells a thing's rows apart, another
of them would have been counted, or counted in another group: a ringing of two bands is of the
band of its least key alone, and the other band has rung less than it did. That number is no
one's: it is handed on.
"""

from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import replace

from core.knowledge.row_identity import row_identity_of
from core.query.plan.bound import (
    BoundColumn,
    BoundComing,
    BoundCondition,
    BoundDimension,
    BoundMeasure,
    BoundOneRow,
    BoundPoint,
    BoundPredicate,
    BoundRowsIn,
    BoundSpec,
    BoundWindow,
    TimedMeasure,
)
from core.query.plan.conditions import required
from core.query.plan.errors import Unsupported
from core.query.plan.expression import cases_of, condition_columns, one_rows_in


def told_by_thing(x: BoundOneRow, column: BoundColumn) -> bool:
    """Whether every row that can be the one of a thing says the same in `column`: it is one of
    those that say the thing, one they are picked among at one value, or one of the row that
    such columns lead to."""
    here = len(x.via)
    if [j.id for j in column.via[:here]] != [j.id for j in x.via]:
        return False
    alike = {c.name for c in x.each}
    alike |= {
        c.column.name
        for c in required(x.among)
        if isinstance(c, BoundPredicate) and c.op in ("=", "in") and len(c.values) == 1
    }
    if len(column.via) == here:
        return column.name in alike
    first = column.via[here]
    leading = {child for child, _ in first.pairs}
    if first.aligned_on is not None:
        leading.add(first.aligned_on[0])
    return leading <= alike


def any_row_does(spec: BoundSpec) -> None:
    """No figure of the question, nor its list of groups, is of rows kept one of each thing in no
    order where another row of a thing would count otherwise."""
    figures: list[BoundMeasure | None] = [x for m in spec.measures for x in (m, m.divided_by) if x]
    for m in figures or [None]:
        _any_does(*_asked_of(spec, m))


def any_row_does_there(r: BoundRowsIn) -> None:
    """The same of the rows a subject has in another table: whose they are, when, what they are
    kept by and what they come to."""
    conditions: list[BoundCondition] = [*r.filters, *(c for _, c in r.kept)]
    columns = [*r.theirs, *(x.date for x in (r.later, r.span) if x is not None)]
    columns += [r.time] if r.time is not None else []
    figures = [*r.having.figures] if isinstance(r.having, BoundComing) else [None]
    for m in figures:
        own, its = _of_a_figure(m)
        _any_does([*conditions, *own], [*columns, *its])


def _any_does(conditions: Sequence[BoundCondition], columns: Iterable[BoundColumn]) -> None:
    asked = [x for c in conditions for x in one_rows_in(c)]
    unordered = [x for x in asked if not x.said]
    if not unordered:
        return
    columns = list(columns)
    read = Counter(x for c in conditions for x in condition_columns(c))
    for x in unordered:
        beside = read.copy()
        beside.subtract(
            c
            for other in asked
            if (other.via, other.mark()) == (x.via, x.mark())
            for c in condition_columns(other)
        )
        others = [*columns, *(c for c, n in beside.items() if n > 0)]
        if x.via or not all(told_by_thing(x, c) for c in others):
            raise Unsupported("plan.unplanned", field="one_row")


def _asked_of(
    spec: BoundSpec, m: BoundMeasure | None
) -> tuple[list[BoundCondition], list[BoundColumn]]:
    """What is asked of the rows a figure of the question counts, or with none its groups are of:
    the conditions they are kept by, and the columns that say in which group and when they are,
    and what else they are tied to."""
    conditions = [c for _, c in spec.filters]
    columns: list[BoundColumn] = []
    for d in spec.dimensions:
        if m is not None and m.overall is not None and d.index not in m.overall.keeps:
            continue
        if d.labels is not None:
            conditions += [c for c, _ in d.labels.branches]
        else:
            columns += _tied_by(d.rows_in) if d.rows_in is not None else _grouped_by(d, m)
    if spec.period is not None:
        time = m.time if isinstance(m, TimedMeasure) else spec.period.column
        columns += [time] if time is not None else []
    for r in spec.rows_in:
        columns += _tied_by(r)
    for w in spec.windows:
        columns += _within(w)
    for n in spec.near:
        columns += n.mine
    if spec.during is not None:
        columns += [*_tied_by(spec.during.rows), spec.during.inside.own]
    own, its = _of_a_figure(m)
    return [*conditions, *own], [*columns, *its]


def _of_a_figure(m: BoundMeasure | None) -> tuple[list[BoundCondition], list[BoundColumn]]:
    """The same of a figure's own: a case of its number chooses by conditions, a count of a
    column's values is of the rows that hold one, and a time since the row before is of rows put
    beside one another."""
    if m is None:
        return [], []
    conditions: list[BoundCondition] = [*m.metric_filters, *m.filters]
    if m.expression is not None:
        conditions += cases_of(m.expression)
    columns = [c for r in m.rows_in for c in _tied_by(r)]
    if m.window is not None:
        columns += _within(m.window)
    if m.gap is not None:
        columns += [m.gap.by, m.gap.per]
    if m.agg == "count" and m.target is not None and m.target.nullable:
        columns.append(m.target)
    return conditions, columns


def _grouped_by(d: BoundDimension, m: BoundMeasure | None) -> Iterator[BoundColumn]:
    """What says in which group of a breakdown a row is. (The name beside a code is the code's.)"""
    column = m.own_date if d.axis and m is not None and m.own_date is not None else d.column
    yield from _as_who(column) if d.grain is None and not d.bins else [column]


def _tied_by(r: BoundRowsIn) -> Iterator[BoundColumn]:
    for column in r.mine:
        yield from _as_who(column)
    for step in (r.later, r.span):
        if step is not None:
            yield step.of


def _within(w: BoundWindow) -> Iterator[BoundColumn]:
    yield w.column
    yield from _read_at(w.anchor)


def _read_at(p: BoundPoint) -> Iterator[BoundColumn]:
    yield from _tied_by(p.rows) if p.rows is not None else [p.column]


def _as_who(column: BoundColumn) -> Iterator[BoundColumn]:
    """What says who a row is by `column`: another identifier too, where this one holds a
    placeholder on some rows (definition table id.per_group)."""
    yield column
    found = row_identity_of(column.table.knowledge, column.name)
    if found is not None:
        yield replace(column, name=found.instead)
