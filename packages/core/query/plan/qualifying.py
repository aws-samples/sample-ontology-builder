"""A filter on related records can qualify a sum without multiplying its inputs.

The chosen relationship can reach a table by a column other than its key. A measurement
that each subject has just one such row today cannot guarantee that about the next read.
When the sum's record is named independently, keep that record once if at least one
related row meets *all* the conditions. Reuse rows_in after binding, so the path is already
known and the conditions can also read that row's parents. No relationship is chosen here.

The record is a row of the counted table, or a row that names one of it by its entire key.
Whatever else the answer reads has to be one value of that record: its own, or one it reaches
by the keys of other tables. Then the breakdown does not matter. The days, the years and the
branches of the same records add up to the same whole.
"""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import replace

from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.row_identity import row_identity_of
from core.query.plan.bound import (
    BoundApplied,
    BoundArithmetic,
    BoundColumn,
    BoundCompared,
    BoundCondition,
    BoundExpression,
    BoundJoin,
    BoundMeasure,
    BoundNumber,
    BoundPredicate,
    BoundRowsIn,
    BoundSpec,
    BoundTable,
    SpecPath,
    TimedMeasure,
)
from core.query.plan.conditions import _flat_at
from core.query.plan.errors import PlanRefusal
from core.query.plan.expression import columns_of, condition_columns
from core.query.plan.resolve_tables import bound_column, other_identifier, table_rules
from core.query.spec import QuerySpec

type Path = tuple[BoundJoin, ...]
type Reading = tuple[SpecPath, str, str, tuple[str, ...]]


def _key(t: BoundTable) -> set[str]:
    return set(t.knowledge.key_columns) if t.knowledge.key_verified else set()


def _branch(base: BoundTable, path: Path) -> Path:
    """The first reference from a subject's entire key to a non-key of another record."""
    subject = base
    for i, join in enumerate(path):
        parent = join.parent
        right = {r for _, r in join.pairs}
        # Binding admits a measured repeat only on a near-unique relationship.
        if not _key(parent) or join.evidence.parent_unique is None:
            return ()
        if not _key(parent) <= right:
            if _key(subject) != {c for c, _ in join.pairs}:
                return ()
            if any(set(k) <= right for k in parent.knowledge.unique_sets):
                return ()
            return path[: i + 1]
        if join.evidence.parent_unique is not True:
            return ()
        subject = parent
    return ()


def _plain(path: Path) -> bool:
    """No implicit relationship choice or extra restrictions on the join itself."""
    if not path or len({j.child for j in path} | {path[-1].parent.id}) != len(path) + 1:
        return False
    return all(
        not j.parent_conditions
        and not j.aligned_on
        and not j.parent.partition_keys
        and not j.parent.latest
        and j.evidence.one_of is None
        for j in path
    )


def _number(e: BoundExpression, cut: int) -> BoundExpression | None:
    """Null-propagating arithmetic of one row, read from the start of its own branch."""
    if isinstance(e, BoundColumn):
        return replace(e, via=e.via[cut:])
    if isinstance(e, BoundNumber):
        return e
    if isinstance(e, BoundArithmetic):
        left, right = _number(e.left, cut), _number(e.right, cut)
        if left is not None and right is not None:
            return replace(e, left=left, right=right)
    if (
        isinstance(e, BoundApplied)
        and e.name == "abs"
        and e.by is None
        and (value := _number(e.value, cut)) is not None
    ):
        return replace(e, value=value)
    return None


def _moved(c: BoundCondition, cut: int) -> BoundCondition | None:
    """Move a conjunction only if no missing parent could satisfy it."""
    # row_conditions already split all_of. An alternative or complement stays intact.
    requires_match = ("=", "<", "<=", ">", ">=", "in", "between", "is not null")
    if isinstance(c, BoundPredicate | BoundCompared) and c.op in requires_match:
        if isinstance(c, BoundPredicate) and c.code_set is None:
            return replace(c, column=replace(c.column, via=c.column.via[cut:]))
        if isinstance(c, BoundCompared):
            left, right = _number(c.left, cut), _number(c.right, cut)
            if left is not None and right is not None:
                return replace(c, left=left, right=right)
    return None


# What reading the same record again, for each related row that passes, does not change.
_SAME_AGAIN = frozenset({"count_distinct", "min", "max"})


def _by_key(join: BoundJoin) -> bool:
    """A row meets one other row at most, by that table's key and not by today's count of them."""
    named = {p for _, p in join.pairs} | {c for c, _, _ in join.parent_conditions}
    key = _key(join.parent)
    return bool(key) and key <= named and join.evidence.parent_unique is True


def _one_value(column: BoundColumn, record: Path) -> bool:
    """Whether each record (`record`: the way to it from the counted table) has one value of a
    column: its own, that of the row it names, or of one that either reaches by keys."""
    after = len(record) if column.via[: len(record)] == record else 0
    return all(map(_by_key, column.via[after:]))


def _figures(spec: BoundSpec) -> tuple[BoundMeasure, ...]:
    """The figures, and those they are divided by."""
    return tuple(x for m in spec.measures for x in (m, m.divided_by) if x is not None)


def _of_the_rows_joined(m: BoundMeasure) -> bool:
    """Whether a figure follows how many rows are joined, as a count of them and an average do,
    or reads what is not a value of the record: other rows of it, or days between two dates."""
    if any((m.rows_in, m.window, m.between, m.gap)):
        return True
    return m.agg != "sum" and m.agg not in _SAME_AGAIN


def _amounts(m: BoundMeasure) -> tuple[BoundColumn, ...]:
    """The columns that what a figure is of is read from."""
    if m.expression is not None:
        return tuple(columns_of(m.expression))
    return () if m.target is None else (m.target,)


def _reads(spec: BoundSpec) -> Iterator[BoundColumn]:
    """The columns the answer reads of each record that can be another table's: the conditions of
    a metric and its date are the counted table's own."""
    for m in _figures(spec):
        yield from _amounts(m)
        yield from (x for c in m.filters for x in condition_columns(c))
        if isinstance(m, TimedMeasure):
            yield m.time
    for d in spec.dimensions:
        yield d.column
        if d.name is not None:
            yield d.name
        if d.labels is not None:
            yield from (x for c, _ in d.labels.branches for x in condition_columns(c))


def _record(base: BoundTable, figures: Iterable[BoundMeasure]) -> Path | None:
    """The way from the counted table to the records every sum adds up. It is () where they are
    that table's own rows. It can be one relationship to a table whose rows each name one of them
    by its entire key: however many name the same one, each of those is joined once. A value of
    the counted row is not, so a sum that reads one needs a relationship measured to name each
    row once. None where the sums are of neither, or not all of the same records."""
    sums = [_amounts(m) for m in figures if m.agg == "sum"]
    if not all(sums):
        return None  # A number alone, added for each row, counts the rows.
    apart = [[c for c in amounts if not _one_value(c, ())] for amounts in sums]
    if not any(apart):
        return ()
    ways = {c.via[:1] for columns in apart for c in columns}
    if len(ways) > 1 or not all(apart):
        return None
    (record,) = ways
    (edge,) = record
    if {left for left, _ in edge.pairs} != _key(base) or not _key(edge.parent):
        return None
    if not _plain(record):
        return None
    single = edge.evidence.cardinality == "1:1" and edge.evidence.parent_unique is True
    theirs = all(c.via[:1] == record for amounts in sums for c in amounts)
    return record if single or theirs else None


def counted_once(path: Path, figures: Sequence[BoundMeasure]) -> bool:
    """Whether figures stay the same when a counted row is read once for each of the rows its key
    has in the table at the end of `path`: each of those names that row by its entire key, and
    the figures are of them alone. An order of two fees has both of them added, each once."""
    if len(path) != 1 or not figures:
        return False
    if {left for left, _ in path[0].pairs} != _key(figures[0].table):
        return False
    for m in figures:
        amounts = _amounts(m)
        theirs = bool(amounts) and all(c.via[:1] == path for c in amounts)
        if any((m.rows_in, m.window, m.between, m.gap)) or not (theirs or m.agg in _SAME_AGAIN):
            return False
    return True


def _part(snapshot: KnowledgeSnapshot, spec: BoundSpec) -> tuple[BoundSpec, BoundJoin] | None:
    base = spec.tables[0]
    figures = _figures(spec)
    if not _key(base) or base.partition_keys or any(map(_of_the_rows_joined, figures)):
        return None
    if any((spec.rows_in, spec.windows, spec.during, spec.near)) or not _by_its_values(spec):
        return None
    record = _record(base, figures)
    if record is None or not all(_one_value(x, record) for x in _reads(spec)):
        return None
    columns = [(at, c, tuple(condition_columns(c))) for at, c in spec.filters]
    branches = {_branch(base, x.via) for _, _, cols in columns for x in cols} - {(), record}
    if len(branches) != 1:
        return None
    (branch,) = branches
    cut = len(branch)
    kept: list[tuple[SpecPath, BoundCondition]] = []
    outer = []
    for at, c, cols in columns:
        if not any(x.via[:cut] == branch for x in cols):
            # Another independent join could still make the sum depend on its matches.
            if not all(_one_value(x, record) for x in cols):
                return None
            outer.append((at, c))
            continue
        if any(x.via != cols[0].via or not _plain(x.via) for x in cols):
            return None
        if not all(map(_by_key, cols[0].via[cut:])) or (moved := _moved(c, cut)) is None:
            return None
        kept.append((at, moved))
    subject = branch[-2].parent if cut > 1 else base
    join = branch[-1]
    other = join.parent
    try:
        mine = tuple(bound_column(subject.knowledge, c, branch[:-1]) for c, _ in join.pairs)
        theirs = tuple(bound_column(other.knowledge, p) for _, p in join.pairs)
        # rows_in compares identities. Only use it where these are the original physical keys.
        if any(other_identifier(x) is not None for x in (*mine, *theirs)):
            return None
        # A lookup does not acquire the other table's local exclusions (D3). A separate
        # scan would, so keep the original plan whenever that would change its test.
        if table_rules(snapshot, other.knowledge):
            return None
    except PlanRefusal:
        return None
    tied = BoundRowsIn(
        source=kept[0][0],
        other=other,
        subject=subject,
        mine=mine,
        theirs=theirs,
        present=True,
        # The relationship reads every row it reaches, whichever days the question is of.
        within="ever",
        filters=(),
        kept=tuple(kept),
        rules=(),
    )
    return replace(spec, filters=tuple(outer), rows_in=(tied,)), join


def _follows(asked: QuerySpec, join: BoundJoin, reached: set[Reading]) -> bool:
    """Whether the conditions name the qualifying relationship, as the plan reads them, or name
    none or only what comes after it: the plan follows the one there is, or refuses. A path named
    from one counted table can be implicit on the other (across.via), which then follows a
    relationship of its own, and no part is moved."""
    from core.query.plan.held import _READS, _walk

    said: dict[tuple[SpecPath, str, str], set[tuple[str, ...]]] = {}
    for i, group in enumerate(asked.filters):
        for c, at in _flat_at(group, f"filters[{i}]"):
            for x in (x for _, x in _walk(c) if isinstance(x, _READS)):
                said.setdefault((at, x.table, x.column), set()).add(tuple(x.via))
    named = {
        (*what, via[via.index(join.id) + 1 :])
        for what, ways in said.items()
        for via in ways
        if join.id in via
    }
    return named <= reached and all(r in named or said[r[:3]] & {(), r[3]} for r in reached)


def _by_its_values(spec: BoundSpec) -> bool:
    """Whether the breakdown is by values rows hold. One by rows elsewhere is another test, and
    a withheld substitute is left to the ordinary identity check, at its original stage."""
    return not any(
        d.rows_in is not None
        or row_identity_of(d.column.table.knowledge, d.column.name) is not None
        for d in spec.dimensions
    )


def qualifying_rows(snapshot: KnowledgeSnapshot, asked: QuerySpec, spec: BoundSpec) -> BoundSpec:
    """The question with its records qualified before they are added: in every part of the answer,
    by the relationship its conditions name or the only one there is, or in none."""
    asked_of = spec.parts or (spec,)
    if spec.roster or not any(m.agg == "sum" for p in asked_of for m in _figures(p)):
        return spec
    parts: list[BoundSpec] = []
    for p in asked_of:
        moved = _part(snapshot, p)
        if moved is None:
            return spec
        part, join = moved
        reached = {
            (at, x.table.id, x.name, tuple(j.id for j in x.via))
            for at, c in part.rows_in[0].kept
            for x in condition_columns(c)
        }
        if not _follows(asked, join, reached):
            return spec
        parts.append(part)
    if not spec.parts:
        return parts[0]
    return replace(spec, parts=tuple(parts))
