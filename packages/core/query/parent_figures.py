"""An average, a middle or a spread of a parent table's columns read over its child's rows.

A figure counts its table's rows (the child) and may read another table's columns through the
joins the analysis measured N:1 from it (a parent). An average whose every column is one
parent's, read over the child's rows, counts each parent row once per child row that reaches
it, and leaves out the parent rows no child row reaches: the conditions of each observatory
averaged over its signals' rows weigh an observatory by its signals, and one with none is not
shown. The middle of the values, and how far they spread, are of the same rows. Such a reading
is refused (its code told to the model's retry, answer._compiled; read so
again, a later path answers) unless each group is one row of the child (the breakdown holds one
of its keys), or one parent row beside a breakdown of the child's own: a key of the parent, or
the columns that join to it, with a column of the child's. Rows kept one of each thing (definition
table cond.one_row) are told apart by what says the thing, as by a key; of things said by the
columns that join a row to its parent, a parent has one at most, and none is counted twice. To
average the parent's own rows, the parent is the figure's table, and the other figures each on
the table it counts meet it on the breakdown (drill-across). BIRD-Interact s2 (2026-12-07): of
422 QuerySpec answers of 10 runs replayed on their knowledge, the 14 read so were all wrong,
none of the 200 right ones.

Nor is it another reading in two steps: an inner question broken down by the child's key makes
of each row the value of the parent it reaches, and an average of those outside is the same one.
Refused as an average over the rows, a writer wrote it so with the largest of each row's one
value (2026-12-27): it is refused too, as the outer question reads the rows themselves. Which
rows the inner question keeps by a place among them (the latest of each parent) may leave one a
parent, and is not read here. A question whose groups are said by the child's rows (the parents
with such a row, and the others) is the parent's own rows broken down by how many there are.

Rows elsewhere that a figure's rows are to have, and the whole a figure is of beside each group's
own, say which rows are read and not how often each: such a figure is read as any other
(2026-12-28).

A sum is not refused: a parent's value summed over its child's rows is also what a unit price
summed over its sales makes. Nor is a least or a greatest: a value read twice is the same. A
published metric is as published. A document's average whose
repeated subject the document or its owner said the weight of (spec Repeats) is as decided.
"""

import re
from collections.abc import Iterable, Iterator, Sequence

from core.query.plan.bound import (
    BoundApplied,
    BoundArithmetic,
    BoundCase,
    BoundColumn,
    BoundCompared,
    BoundCondition,
    BoundDimension,
    BoundElapsed,
    BoundJoin,
    BoundMapped,
    BoundMeasure,
    BoundOneRow,
    BoundPredicate,
    BoundRounded,
    BoundSpec,
    BoundSquareRoot,
    BoundTable,
    BoundTree,
    ways,
)
from core.query.plan.conditions import required
from core.query.plan.expression import moment_columns
from core.query.spec import SPREADS

CODE = "figure.parent_over_child_rows"

# The figures a value read twice weighs in twice.
OF_EVERY_ROW: frozenset[str] = frozenset({"avg", "median"}) | SPREADS

# An inner question's column as the one over it reads it (plan.resolve._over): a breakdown, a
# figure.
_INNER = re.compile(r"d(\d+)|m(\d+)")

# A table as a figure's rows reach it: its id and the joins from the counted table.
Position = tuple[str, tuple[BoundJoin, ...]]


def _positions(column: BoundColumn) -> list[Position]:
    """Where a column is read, by each relationship it may be read by (bound.ways)."""
    return [(column.table.id, way) for way in ways(column.via)]


def _columns(node: object) -> Iterator[BoundColumn]:
    """Every column an expression or a condition reads."""
    if isinstance(node, BoundColumn):
        yield node
    elif isinstance(node, BoundMapped | BoundPredicate):
        yield node.column
    elif isinstance(node, BoundElapsed):
        yield from moment_columns(node.start)
        yield from moment_columns(node.end)
    elif isinstance(node, BoundSquareRoot | BoundRounded):
        yield from _columns(node.value)
    elif isinstance(node, BoundApplied):
        for number in node.numbers():
            yield from _columns(number)
    elif isinstance(node, BoundArithmetic | BoundCompared):
        yield from _columns(node.left)
        yield from _columns(node.right)
    elif isinstance(node, BoundCase):
        for condition, value in node.branches:
            yield from _columns(condition)
            yield from _columns(value)
        yield from _columns(node.otherwise)
    elif isinstance(node, BoundOneRow):
        yield from node.each
    elif isinstance(node, BoundTree):
        for item in node.items:
            yield from _columns(item)


def _keys(table: BoundTable) -> list[frozenset[str]]:
    """The column sets that are one row of the table: its unique sets, its verified key."""
    known = table.knowledge
    keys = [frozenset(s) for s in known.unique_sets if s]
    if known.key_verified and known.key_columns:
        keys.append(frozenset(known.key_columns))
    return keys


def _plain(d: BoundDimension) -> bool:
    """A breakdown by the column itself: not its labels, bins, buckets or rows elsewhere."""
    return d.labels is None and not d.bins and d.rows_in is None and d.grain is None


def _plainly(measure: BoundMeasure) -> bool:
    """A figure of what its rows hold, with nothing asked of how often one counts: no published
    metric, weight decided, window or divisor of its own. Which rows count (those that have rows
    elsewhere), and of which group (the whole beside each group's own), asks nothing of it."""
    shaped = (measure.window, measure.gap, measure.between, measure.by)
    return not any((measure.metric, measure.weighed, *shaped)) and measure.divided_by is None


def _groups(spec: BoundSpec, measure: BoundMeasure) -> Sequence[BoundDimension]:
    """The breakdowns a figure is counted by: the question's, or those the whole it is of keeps
    (definition table measure.overall)."""
    if measure.overall is None:
        return spec.dimensions
    return [d for d in spec.dimensions if d.index in measure.overall.keeps]


def _figure_reads(measure: BoundMeasure) -> list[BoundColumn]:
    return [*([measure.target] if measure.target else []), *_columns(measure.expression)]


def _own_conditions(measure: BoundMeasure) -> tuple[BoundCondition, ...]:
    return (*measure.metric_filters, *measure.filters)


def _parent_read(spec: BoundSpec, measure: BoundMeasure) -> BoundTable | None:
    """The parent whose columns alone such a figure reads over the counted table's rows, when
    no group is one row of the counted table, nor one parent row beside a breakdown of its
    own."""
    if measure.agg not in OF_EVERY_ROW or not _plainly(measure):
        return None
    kept = (*(c for _, c in spec.filters), *_own_conditions(measure))
    return _one_parent(measure.table, _figure_reads(measure), _groups(spec, measure), kept)


def _one_parent(
    counted: BoundTable,
    read: Sequence[BoundColumn],
    dimensions: Sequence[BoundDimension],
    kept: Iterable[BoundCondition],
) -> BoundTable | None:
    """_parent_read, of the columns read of each counted row `kept` keeps."""
    if not read:
        return None
    first, *others = map(_positions, read)
    # One parent's, by a relationship every one of them may be read by.
    chains = [chain for table, chain in first if all((table, chain) in at for at in others)]
    things = [
        frozenset(c.name for c in x.each)
        for x in required(kept)
        if isinstance(x, BoundOneRow) and not x.via
    ]
    parents = [_over_children(dimensions, counted, chain, things) for chain in chains]
    return parents[0] if parents and all(parents) else None


def _parent_read_within(
    bound: BoundSpec, measure: BoundMeasure
) -> tuple[BoundTable, BoundTable] | None:
    """The parent such a figure over an inner question reads, and the table whose rows it
    weighs it by: each inner group is one row of that table, and what a figure makes of one row
    by the parent's columns alone is the parent's."""
    inner = bound.inner
    if inner is None or measure.agg not in OF_EVERY_ROW or not _plainly(measure):
        return None
    # A row kept by its place among the rows (the latest of each parent) may be one a parent.
    placed = {f"m{d.index}" for d in inner.derived}
    outer = (*(c for _, c in bound.filters), *_own_conditions(measure))
    chosen = any(column.name in placed for c in outer for column in _columns(c))
    if chosen or inner.top or inner.offset or inner.compare:
        return None
    asked = [_INNER.fullmatch(column.name) for column in _figure_reads(measure)]
    if not all(asked):
        return None
    held = {m.index: (part, m) for part in inner.parts or (inner,) for m in part.measures}
    places = [int(at[2]) for at in asked if at and at[2]]
    figures = [held[at] for place in places for at in inner.comes_to(place)]
    of = [(part, m.table) for part, m in figures] or [(inner, table) for table in inner.tables]
    if len({table.id for _, table in of}) != 1:
        return None
    if not all(_plainly(m) and m.overall is None for _, m in figures):
        return None
    part, child = of[0]
    groups = {d.index: d for d in part.dimensions}
    own = {d.column.name for d in groups.values() if _plain(d) and _is_own(child, d.column)}
    shown = [groups[int(at[1])] for at in asked if at and at[1]]
    if not any(key <= own for key in _keys(child)) or not all(map(_plain, shown)):
        return None
    read = [d.column for d in shown] + [c for _, m in figures for c in _figure_reads(m)]
    said = [c for _, m in figures for c in _own_conditions(m)]
    if len(figures) > 1:
        # What one of them keeps of the row says something of it beside the other's value.
        read += [column for c in said for column in _columns(c)]

    def of_rows(d: BoundDimension) -> BoundDimension:
        """An outer breakdown by an inner one as it is: that one, of the counted rows."""
        at = _INNER.fullmatch(d.column.name)
        return groups[int(at[1])] if at and at[1] and _plain(d) else d

    kept = [*(c for _, c in part.filters), *said]
    parent = _one_parent(child, read, [of_rows(d) for d in _groups(bound, measure)], kept)
    return (parent, child) if parent is not None else None


def _is_own(table: BoundTable, column: BoundColumn) -> bool:
    """Whether a column is one of the counted table's own row."""
    return (table.id, ()) in _positions(column)


def _over_children(
    dimensions: Sequence[BoundDimension],
    counted: BoundTable,
    chain: tuple[BoundJoin, ...],
    things: list[frozenset[str]],
) -> BoundTable | None:
    """The parent `chain` ends at where its columns are read over the counted table's rows
    (_parent_read). `things`: the columns every row counted is the one kept of."""
    if not chain or not any(j.evidence.cardinality == "N:1" for j in chain):
        return None
    tables = [counted, *(j.parent for j in chain)]
    along: list[Position] = [(t.id, chain[:k]) for k, t in enumerate(tables)]
    # joining[k]: the columns of tables[k] that join it to tables[k + 1].
    joining = [frozenset(child for child, _ in j.pairs) for j in chain]
    grouped: dict[Position, set[str]] = {}
    for d in dimensions:
        if _plain(d):
            for at in _positions(d.column):
                grouped.setdefault(at, set()).add(d.column.name)

    def held(k: int, columns: frozenset[str]) -> bool:
        return bool(columns) and columns <= grouped.get(along[k], set())

    if any(held(0, key) for key in (*_keys(tables[0]), *things)):
        return None  # each group one row of the counted table: its parent's value
    if len(chain) == 1 and any(thing <= joining[0] for thing in things):
        return None  # each parent of one row counted at most
    one_parent = any(
        held(k - 1, joining[k - 1]) or any(held(k, key) for key in _keys(tables[k]))
        for k in range(1, len(tables))
    )

    def parents(d: BoundDimension) -> bool:
        """A breakdown of the parents: a column along the joins, or the counted table's
        own columns that join it to them."""
        at = _positions(d.column)
        return not set(at).isdisjoint(along[1:]) or (
            along[0] in at and _plain(d) and d.column.name in joining[0]
        )

    if one_parent and not all(parents(d) for d in dimensions):
        return None  # one parent row beside the counted table's own breakdown
    return tables[-1]


def _specs(bound: BoundSpec) -> Iterator[BoundSpec]:
    """The specs whose figures are read each over its own rows: a drill-across's parts (the
    whole's breakdown is its first part's), an inner query."""
    if bound.parts:
        for part in bound.parts:
            yield from _specs(part)
    else:
        yield bound
    if bound.inner is not None:
        yield from _specs(bound.inner)


def parent_over_child(bound: BoundSpec) -> tuple[str, dict[str, str]] | None:
    """The refusal (code, params) of the first figure a bound spec reads so of a parent's
    columns over its child's rows (module docstring); None when none."""
    for spec in _specs(bound):
        for measure in spec.measures:
            parent, child = _parent_read(spec, measure), measure.table
            if parent is None and (within := _parent_read_within(spec, measure)) is not None:
                parent, child = within
            if parent is not None:
                return CODE, {
                    "measure": measure.label,
                    "parent": parent.label or parent.name,
                    "parent_id": parent.id,
                    "table": child.label or child.name,
                    "table_id": child.id,
                }
    return None
