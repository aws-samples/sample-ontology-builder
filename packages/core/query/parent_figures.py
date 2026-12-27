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

A sum is not refused: a parent's value summed over its child's rows is also what a unit price
summed over its sales makes. Nor is a least or a greatest: a value read twice is the same. A
published metric is as published. A document's average whose
repeated subject the document or its owner said the weight of (spec Repeats) is as decided.
"""

from collections.abc import Iterator

from core.query.plan.bound import (
    BoundArithmetic,
    BoundCase,
    BoundColumn,
    BoundCompared,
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


def _parent_read(spec: BoundSpec, measure: BoundMeasure) -> BoundTable | None:
    """The parent whose columns alone such a figure reads over the counted table's rows, when
    no group is one row of the counted table, nor one parent row beside a breakdown of its
    own."""
    if measure.agg not in OF_EVERY_ROW or measure.metric or measure.weighed:
        return None
    shaped = (measure.window, measure.gap, measure.between, measure.by, measure.overall)
    if any(shaped) or measure.rows_in or measure.divided_by is not None:
        return None
    read = [*([measure.target] if measure.target else []), *_columns(measure.expression)]
    if not read:
        return None
    first, *others = map(_positions, read)
    # One parent's, by a relationship every one of them may be read by.
    chains = [chain for table, chain in first if all((table, chain) in at for at in others)]
    asked = required((*(c for _, c in spec.filters), *measure.metric_filters, *measure.filters))
    things = [
        frozenset(c.name for c in x.each) for x in asked if isinstance(x, BoundOneRow) and not x.via
    ]
    parents = [_over_children(spec, measure.table, chain, things) for chain in chains]
    return parents[0] if parents and all(parents) else None


def _over_children(
    spec: BoundSpec,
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
    for d in spec.dimensions:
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

    if one_parent and not all(parents(d) for d in spec.dimensions):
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
            parent = _parent_read(spec, measure)
            if parent is not None:
                child = measure.table
                return CODE, {
                    "measure": measure.label,
                    "parent": parent.label or parent.name,
                    "parent_id": parent.id,
                    "table": child.label or child.name,
                    "table_id": child.id,
                }
    return None
