"""A filter on related records can qualify a sum without multiplying its inputs.

The chosen relationship can reach a table by a column other than its key. A measurement
that each subject has just one such row today cannot guarantee that about the next read.
When the sum's record is named independently, keep that record once if at least one
related row meets *all* the conditions. Reuse rows_in after binding, so the path is already
known and the conditions can also read that row's parents. No relationship is chosen here.
"""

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
    BoundNumber,
    BoundPredicate,
    BoundRowsIn,
    BoundSpec,
    BoundTable,
    SpecPath,
)
from core.query.plan.conditions import _flat_at
from core.query.plan.days_said import _when
from core.query.plan.errors import PlanRefusal
from core.query.plan.expression import condition_columns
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


def _record(spec: BoundSpec, branch: Path, filtered: set[str]) -> bool:
    """There is one sum across all parts. Its record can be the metric's own record or
    an amount reached independently from a subject the question counts once by key."""
    base = spec.tables[0]
    counted = set()
    amount = None
    for m in spec.measures:
        if any((m.filters, m.metric_filters, m.rows_in, m.window, m.between, m.gap)):
            return False
        if any((m.name, m.divided_by, m.count_all_inputs, m.once, m.overall, m.weighed, m.whole)):
            return False
        if m.agg == "count_distinct" and m.target is not None and not m.target.via:
            counted.add(m.target.name)
        elif m.agg != "sum":
            return False
        elif m.metric:
            if m.target is None or m.target.via:
                return False
        elif isinstance(m.expression, BoundColumn):
            amount = m.expression
        else:
            return False
    if amount is None:
        return True
    if len(_key(base)) != 1 or not _key(base) <= counted:
        return False
    if not amount.via_selected or len(amount.via) != 1 or not _plain(amount.via):
        return False
    edge = amount.via[0]
    return (
        len(branch) == 1
        and edge.parent.id not in filtered
        and edge.evidence.cardinality == "1:1"
        and edge.evidence.parent_unique is True
        and {left for left, _ in edge.pairs} == _key(base)
        and bool(_key(edge.parent))
    )


def _part(snapshot: KnowledgeSnapshot, spec: BoundSpec) -> tuple[BoundSpec, BoundJoin] | None:
    base = spec.tables[0]
    if not _key(base) or any((base.partition_keys, spec.rows_in, spec.period)):
        return None
    columns = [(at, c, tuple(condition_columns(c))) for at, c in spec.filters]
    branches = {_branch(base, x.via) for _, _, cols in columns for x in cols}
    branches.discard(())
    if len(branches) != 1:
        return None
    (branch,) = branches
    filtered = {j.parent.id for _, _, cols in columns for x in cols for j in x.via}
    if not _record(spec, branch, filtered):
        return None
    cut = len(branch)
    kept: list[tuple[SpecPath, BoundCondition]] = []
    outer = []
    for at, c, cols in columns:
        if any(_when(x, x.table) for x in cols):
            return None
        if not any(x.via[:cut] == branch for x in cols):
            # Another independent join could still make the sum depend on its matches.
            if any(x.via != branch[: len(x.via)] for x in cols):
                return None
            outer.append((at, c))
            continue
        if any(x.via != cols[0].via or not _plain(x.via) for x in cols):
            return None
        if any(
            not _key(j.parent)
            or not _key(j.parent) <= {p for _, p in j.pairs}
            or j.evidence.parent_unique is not True
            for j in cols[0].via[cut:]
        ):
            return None
        if (moved := _moved(c, cut)) is None:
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
        within="question",
        filters=(),
        kept=tuple(kept),
        rules=(),
    )
    return replace(spec, filters=tuple(outer), rows_in=(tied,)), join


def _named(asked: QuerySpec, join: BoundJoin) -> set[Reading]:
    """The exact conditions and paths named through the qualifying relationship.

    A path named from one counted table can be implicit on the other (across.via).
    Conversely, choosing a path from a parent does not choose how to reach that parent.
    """
    from core.query.plan.held import _routes_in

    return {
        (at, table, column, via[via.index(join.id) + 1 :])
        for i, group in enumerate(asked.filters)
        for c, at in _flat_at(group, f"filters[{i}]")
        for table, column, via in _routes_in(c)
        if join.id in via
    }


def _own_group(spec: BoundSpec) -> bool:
    """The breakdown uses a column of the records being summed, independently of the test."""
    if spec.parts or len(spec.tables) != 1 or len(spec.measures) != 1 or len(spec.dimensions) != 1:
        return False
    amount = spec.measures[0]
    group = spec.dimensions[0]
    column = group.column
    if not amount.metric or column.via or column.table.id != amount.table.id:
        return False
    if group.name is not None or group.code_domain is not None or group.fill:
        return False
    if group.plain:
        # Leave a withheld substitute to the ordinary identity check, at its original stage.
        return row_identity_of(column.table.knowledge, column.name) is None
    # A metric can choose a different date from the one asked for (single._bucket_column).
    return (
        group.grain == "month"
        and group.axis
        and group.observed
        and column.type.lower() == "date"
        and (amount.own_date is None or amount.own_date == column)
    )


def qualifying_rows(snapshot: KnowledgeSnapshot, asked: QuerySpec, spec: BoundSpec) -> BoundSpec:
    """Every part of the same answer must use the same test on the same subject."""
    if not spec.filters or sum(m.agg == "sum" for m in spec.measures) != 1:
        return spec
    if any((spec.inner, spec.period, spec.during, spec.near, spec.windows)):
        return spec
    if any((spec.rows_in, spec.derived, spec.compare, spec.labels, spec.axes, spec.shares)):
        return spec
    if spec.rows or spec.roster:
        return spec
    if any(p.dimensions for p in spec.parts) or (spec.dimensions and not _own_group(spec)):
        return spec
    parts: list[BoundSpec] = []
    bridge = None
    for p in spec.parts or (spec,):
        moved = _part(snapshot, p)
        if moved is None:
            return spec
        part, join = moved
        if bridge is None:
            bridge = join
            named = _named(asked, join)
        reached = {
            (at, x.table.id, x.name, tuple(j.id for j in x.via))
            for at, c in part.rows_in[0].kept
            for x in condition_columns(c)
        }
        if bridge != join or named != reached:
            return spec
        parts.append(part)
    if not spec.parts:
        return parts[0]
    return replace(spec, parts=tuple(parts))
