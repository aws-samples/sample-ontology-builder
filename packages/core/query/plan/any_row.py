"""Rows kept one of each thing where nothing says which (definition table cond.one_row, a condition
of no order).

"The same ringing noted twice is one ringing": any of a thing's rows is as good as another, so the
row is picked last and which one it is may change no number. What is counted is then things: of the
rows that hold all that is asked of a row, each group counts those alike in what says the thing
once (`BoundOnce`), and the condition is that a row can be the thing's at all
(`BoundOneRow.every`). A ringing of two bands is counted in both, so that the bands come to more
than the whole: such counts are not added up.

A figure of a value of the row does ask which row it is, and so does a condition that a row need
not hold (an alternative, a case, a label). It is the one of the least key there, as long as all
that is asked of a row besides says the same of every row that can be the one: what says the
thing, what they are picked among at one value, and what a relationship reaches by those. Where
something tells a thing's rows apart, another of them would have been counted otherwise. That
number is no one's: it is handed on.
"""

from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence, Set
from dataclasses import dataclass, replace

from core.knowledge.row_identity import row_identity_of
from core.query.plan.bound import (
    BoundColumn,
    BoundComing,
    BoundCondition,
    BoundDimension,
    BoundMeasure,
    BoundOnce,
    BoundOneRow,
    BoundPoint,
    BoundPredicate,
    BoundRowsIn,
    BoundSpec,
    BoundWindow,
    SpecPath,
    TimedMeasure,
)
from core.query.plan.conditions import required
from core.query.plan.errors import ResolveError, Unsupported
from core.query.plan.expression import cases_of, condition_columns, one_rows_in

type _Kept = tuple[tuple[SpecPath, BoundCondition], ...]


@dataclass(frozen=True)
class _Asked:
    """What is asked of the rows a figure is of: the conditions a row has to hold, the question's
    (`kept`) and the figure's own (`own`), those a label (`labels`) or a case of its number
    (`cases`) chooses by, and the columns that say in which group a row is (`groups`), that the
    figure reads by itself (`its`) and that the question does (`beside`)."""

    kept: Sequence[BoundCondition]
    own: Sequence[BoundCondition] = ()
    labels: Sequence[BoundCondition] = ()
    cases: Sequence[BoundCondition] = ()
    groups: Sequence[BoundColumn] = ()
    its: Sequence[BoundColumn] = ()
    beside: Sequence[BoundColumn] = ()
    windowed: bool = False


def told_by_thing(x: BoundOneRow, column: BoundColumn) -> bool:
    """Whether every row that can be the one of a thing says the same in `column`: it is one of
    those that say the thing, one they are picked among at one value, or one of the row that
    such columns lead to."""
    return _said_by(_alike([x]), column)


def _alike(those: Iterable[BoundOneRow]) -> set[str]:
    """The columns of its table that every row that can be a thing's says the same in."""
    those = list(those)
    held = [c for x in those for c in required(x.among) if isinstance(c, BoundPredicate)]
    alike = {c.name for x in those for c in x.each}
    return alike | {c.column.name for c in held if c.op in ("=", "in") and len(c.values) == 1}


def _said_by(alike: Set[str], column: BoundColumn) -> bool:
    if not column.via:
        return column.name in alike
    first = column.via[0]
    leading = {child for child, _ in first.pairs}
    if first.aligned_on is not None:
        leading.add(first.aligned_on[0])
    return leading <= alike


def _last(c: BoundCondition) -> BoundCondition:
    return replace(c, every=True) if isinstance(c, BoundOneRow) and not c.said else c


def things_counted(spec: BoundSpec) -> BoundSpec:
    """The question with each count of rows kept so read as one of things."""
    if not spec.measures:
        _once(_asked_of(spec, None), counts=False)
        return spec
    kept, measures = _figures_read(spec.filters, spec.measures, lambda m: _asked_of(spec, m))
    return replace(spec, filters=kept, measures=measures)


def things_counted_there(r: BoundRowsIn) -> BoundRowsIn:
    """The same of the rows a subject has in another table: that it has one, or what they come
    to."""
    kept = [*r.filters, *(c for _, c in r.kept)]
    beside = [*r.theirs, *(x.date for x in (r.later, r.span) if x is not None)]
    beside += [r.time] if r.time is not None else []
    having = r.having
    if isinstance(having, BoundComing):

        def asked(m: BoundMeasure) -> _Asked:
            return replace(_of_a_figure(m), kept=kept, beside=beside)

        read, figures = _figures_read(r.kept, having.figures, asked)
        return replace(r, kept=read, having=replace(having, figures=figures))
    column = having.column if having is not None else None
    valued = [column] if column is not None and column.nullable else []
    counts = having is None or having.agg == "count"
    once = _once(_Asked(kept, its=valued if counts else [], beside=beside), counts)
    if once is None:
        return r
    r = replace(r, kept=tuple((at, _last(c)) for at, c in r.kept))
    return r if having is None else replace(r, having=replace(having, once=once))


def _figures_read[M: BoundMeasure](
    kept: _Kept, measures: Sequence[M], asked: Callable[[BoundMeasure], _Asked]
) -> tuple[_Kept, tuple[M, ...]]:
    """The conditions several figures are of and those figures, each as it reads them: where one
    counts things, a condition they share is that a row can be the thing's, and a figure of a
    value of the row holds it by itself to the one kept."""
    figures = [x for m in measures for x in (m, m.divided_by) if x is not None]
    found = [_once(asked(m), counts=m.agg == "count" and m.gap is None) for m in figures]
    asks = [c for _, c in kept if isinstance(c, BoundOneRow) and not c.said]
    shared = tuple(replace(c, source="") for c in asks)  # written once, in the question's place
    apart = bool(shared) and None in found
    if apart and all(_one_told(asked(m)) for m in figures):
        found, apart = [None for _ in figures], False  # the same of the row kept: read once
    things = iter(found)

    def read[F: BoundMeasure](m: F) -> F:
        once = next(things)
        filters = m.filters
        if once is not None:
            filters = tuple(_last(c) for c in filters)
        elif apart:
            filters = (*shared, *filters)
        divided = read(m.divided_by) if m.divided_by is not None else None
        return replace(m, once=once, filters=filters, divided_by=divided)

    if any(found):
        kept = tuple((at, _last(c)) for at, c in kept)
    return kept, tuple(read(m) for m in measures)


def _once(asked: _Asked, counts: bool) -> BoundOnce | None:
    """The things a figure (`counts`: of the number of its rows) counts each once: none where it is
    of the row kept of each, or none is. Handed on where it is of no number."""
    conditions = [*asked.kept, *asked.own]
    once = [c for c in conditions if isinstance(c, BoundOneRow) and not c.said]
    every = [
        x for c in (*conditions, *asked.labels, *asked.cases) for x in one_rows_in(c) if not x.said
    ]
    if not every:
        return None
    if not counts or len(once) < len(every):
        if not _one_told(asked):
            raise Unsupported("plan.unplanned", field="one_row")
        for x in every:
            _in_order(x)
        return None
    if any(x.via for x in once) or len({frozenset(c.name for c in x.each) for x in once}) > 1:
        raise Unsupported("plan.unplanned", field="one_row")
    groups = [*asked.groups, *(x for c in asked.labels for x in condition_columns(c))]
    alike = _alike(once)
    # What the question picks among is so of all its figures' rows, what one of them does is not.
    shared = _alike([*(c for c in once if c in asked.kept), replace(once[0], among=())])
    its = [*asked.its, *(x for c in asked.own for x in _asks(c))]
    return BoundOnce(
        each=once[0].each,
        spread=not all(_said_by(alike, c) for c in groups),
        mixed=asked.windowed or not all(_said_by(shared, c) for c in its),
    )


def _asks(c: BoundCondition) -> Iterator[BoundColumn]:
    """The columns a figure's own condition keeps a row by, of a thing's any row what it can be
    picked among."""
    if isinstance(c, BoundOneRow) and not c.said:
        for inner in c.among:
            yield from condition_columns(inner)
    else:
        yield from condition_columns(c)


def _in_order(x: BoundOneRow) -> None:
    """Rows of no order and no counted key: a different one kept each time."""
    if not x.keyed:
        raise ResolveError(
            "condition.one_row_order",
            table=x.table.id,
            table_label=x.table.label or x.table.id,
            each=", ".join(c.label for c in x.each),
        )


def _one_told(asked: _Asked) -> bool:
    """Whether all that is asked of a row besides says the same of every row that can be the one
    kept of its thing."""
    conditions = [*asked.kept, *asked.own, *asked.labels, *asked.cases]
    columns = [*asked.groups, *asked.its, *asked.beside]
    every = [x for c in conditions for x in one_rows_in(c)]
    read = Counter(x for c in conditions for x in condition_columns(c))
    for x in every:
        if x.said:
            continue
        beside = read.copy()
        same = (other for other in every if (other.via, other.mark()) == (x.via, x.mark()))
        beside.subtract(c for other in same for c in condition_columns(other))
        others = [*columns, *(c for c, n in beside.items() if n > 0)]
        if x.via or not all(told_by_thing(x, c) for c in others):
            return False
    return True


def _asked_of(spec: BoundSpec, m: BoundMeasure | None) -> _Asked:
    """What is asked of the rows a figure of the question is of, or with none its groups."""
    labels: list[BoundCondition] = []
    groups: list[BoundColumn] = []
    for d in spec.dimensions:
        if m is not None and m.overall is not None and d.index not in m.overall.keeps:
            continue
        if d.labels is not None:
            labels += [c for c, _ in d.labels.branches]
        else:
            groups += _tied_by(d.rows_in) if d.rows_in is not None else _grouped_by(d, m)
    beside: list[BoundColumn] = []
    if spec.period is not None:
        time = m.time if isinstance(m, TimedMeasure) else spec.period.column
        beside += [time] if time is not None else []
    for r in spec.rows_in:
        beside += _tied_by(r)
    for w in spec.windows:
        beside += _within(w)
    for n in spec.near:
        beside += n.mine
    if spec.during is not None:
        beside += [*_tied_by(spec.during.rows), spec.during.inside.own]
    asked = _of_a_figure(m) if m is not None else _Asked(())
    kept = [c for _, c in spec.filters]
    return replace(asked, kept=kept, labels=labels, groups=groups, beside=beside)


def _of_a_figure(m: BoundMeasure) -> _Asked:
    """What a figure asks by itself. A count of values is of the rows that hold one, and a time
    since the row before of rows put beside one another."""
    its = [c for r in m.rows_in for c in _tied_by(r)]
    if m.window is not None:
        its += _within(m.window)
    if m.gap is not None:
        its += [m.gap.by, m.gap.per]
    if m.agg == "count" and m.target is not None and m.target.nullable:
        its.append(m.target)
    if m.agg == "count" and m.between is not None:
        its += [*_read_at(m.between.start), *_read_at(m.between.end)]
    return _Asked(
        kept=(),
        own=[*m.metric_filters, *m.filters],
        cases=[*cases_of(m.expression)] if m.expression is not None else [],
        its=its,
        windowed=m.window is not None,
    )


def _grouped_by(d: BoundDimension, m: BoundMeasure | None) -> Iterator[BoundColumn]:
    """What says in which group of a breakdown a row is. (The name beside a code is the code's.)"""
    column = m.own_date if d.axis and m is not None and m.own_date is not None else d.column
    yield from _as_who(column)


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
