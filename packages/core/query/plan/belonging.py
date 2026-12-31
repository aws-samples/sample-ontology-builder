"""What a question asks of a table's rows by the rows that belong to them (definition table
across.belonging).

Asked for the number of drivers, claims and repairs of the claims over a limit, a question counts
three tables and keeps them by a column of one. A repair is of a claim, and is kept by its claim's.
A driver is not: each claim is of one driver, who may have many, so no column of a driver says it,
and the whole question was left to a path that reads no definition (2026-12-31: five of the sixteen
times a question of that shape was written). What it asks of the drivers is which have such a
claim.

So a row of that table is kept where a row that belongs to it meets every one of the conditions it
cannot hold itself, one such row all of them, and is counted once however many do. After binding
that is a rows_in like any other: the rows elsewhere are read by their own table's rules, the
answer says which were asked for, and nothing is joined that could count a row twice.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from core.knowledge.model import KnowledgeSnapshot
from core.query.plan.bound import BoundRowsIn, BoundSpec, SpecPath
from core.query.plan.conditions import row_conditions
from core.query.plan.resolve_tables import (
    _reached,
    _table,
    bound_column,
    bound_table,
    join_path,
    relationships,
    table_rules,
)
from core.query.spec import (
    Condition,
    ConditionTree,
    QuerySpec,
    condition_leaves,
    one_rows,
    things_asked,
    with_columns,
)

type Written = Condition | ConditionTree
# A condition of the question, its place, and whether a definition placed there says it.
type Asked = tuple[Written, SpecPath, bool]
# A column as it is written: its table, its name and the joins named to it.
type Named = tuple[str, str, tuple[str, ...]]


@dataclass(frozen=True)
class Belonging:
    """The conditions a part's rows are kept by where one of the rows of `table` that belong to
    them holds them all, each as those rows read it, by its place in the question."""

    table: str
    conditions: tuple[tuple[SpecPath, Written], ...]


def named_in(c: Written) -> list[Named]:
    """Every column of the row a condition reads."""
    found: list[Named] = []

    def read(table: str, column: str, via: Sequence[str]) -> tuple[str, str, Sequence[str]]:
        found.append((table, column, tuple(via)))
        return table, column, via

    with_columns(c, read)
    return found


def belonging(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    table: str,
    asked: Sequence[Asked],
    holds: Callable[[Named, bool], bool],
    said_there: Callable[[str, Written, bool], Written | None],
) -> Belonging | None:
    """Whose rows hold the conditions that those of `table` do not: of the tables named in them,
    the one whose rows are each of one of these by one relationship and read all of the
    conditions. `holds`: whether a row of `table` holds a column; `said_there`: a condition as the
    rows of another table read it, None where they do not. None where there is no such table, or
    two; and of what those rows could be read by in more ways than one: over a period or by days
    that are dated apart, one row of each thing, or within the scope a default gives each table."""
    if spec.defaulted or not _of_no_time(spec):
        return None
    if not all(_theirs(c, told, holds) for c, _, told in asked):
        return None
    conditions = [c for c, _, _ in asked]
    if any(True for _ in one_rows(conditions)) or any(True for _ in things_asked(conditions)):
        return None
    if any(isinstance(x, Condition) and x.reading for c in conditions for x in condition_leaves(c)):
        return None
    found = []
    for of in sorted({t for c in conditions for t, _, _ in named_in(c)} - {table}):
        ways = relationships(snapshot, of, table)
        if len(ways) != 1 or not _undated(snapshot, of, *(j.parent_table for j in ways[0][0])):
            continue
        said = [(at, said_there(of, c, told)) for c, at, told in asked]
        held = tuple((at, c) for at, c in said if c is not None)
        if len(held) == len(said):
            found.append(Belonging(of, held))
    return found[0] if len(found) == 1 else None


def _of_no_time(spec: QuerySpec) -> bool:
    """Whether nothing the question asks says which days any of its rows are of."""
    timed = spec.period or spec.windows or spec.during or spec.near or spec.rows_in
    return not timed and not any(d.time_grain or d.fill or d.rows_in for d in spec.dimensions)


def _undated(snapshot: KnowledgeSnapshot, *tables: str) -> bool:
    return not any(_table(snapshot, t).temporal_partition_keys for t in tables)


def _theirs(c: Written, told: bool, holds: Callable[[Named, bool], bool]) -> bool:
    """Whether the rows elsewhere are asked for by each of what a condition gives to choose from:
    the drivers of a claim over a limit, or in good standing, are not those of such a claim."""
    if isinstance(c, ConditionTree) and c.all_of:
        return all(_theirs(x, told, holds) for x in c.all_of)
    if isinstance(c, ConditionTree) and (c.any_of or c.none_of):
        return not any(all(holds(n, told) for n in named_in(x)) for x in _alternatives(c))
    return True


def _alternatives(c: ConditionTree) -> list[Written]:
    """The conditions at the leaves of a choice, each as one written alone."""
    found: list[Written] = []
    for x in (*c.all_of, *c.any_of, *c.none_of):
        nested = isinstance(x, ConditionTree) and (x.all_of or x.any_of or x.none_of)
        found += _alternatives(x) if isinstance(x, ConditionTree) and nested else [x]
    return found


def with_belonging(
    snapshot: KnowledgeSnapshot, table: str, bound: BoundSpec, asked: Belonging
) -> BoundSpec:
    """A part of `table` kept to its rows that such rows belong to."""
    other = _table(snapshot, asked.table)
    keys = [parent for _, parent in join_path(snapshot, other.id, table)[-1].pairs]
    kept = tuple(
        (path, condition)
        for at, c in asked.conditions
        for _, condition, path in row_conditions(
            snapshot, other.id, c, "-", at.replace("[", ".").replace("]", ""), at
        )
    )
    rules = table_rules(snapshot, other)
    there = BoundRowsIn(
        source=kept[0][0],
        other=bound_table(other),
        subject=bound_table(_table(snapshot, table)),
        mine=tuple(bound_column(_table(snapshot, table), k) for k in keys),
        theirs=tuple(_reached(snapshot, other.id, table, k) for k in keys),
        filters=(),
        rules=rules,
        present=True,
        within="question",
        kept=kept,
    )
    read = bound.rules if other.id in dict(bound.rules) else (*bound.rules, (other.id, rules))
    return replace(bound, rows_in=(*bound.rows_in, there), rules=read)
