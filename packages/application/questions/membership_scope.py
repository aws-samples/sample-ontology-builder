"""Serve membership metadata only when its complete bound reading remains visible."""

from application.projects.access import reads_within
from core.query.answer import Answer
from core.query.firewall import DataScope
from core.query.read import (
    Read,
    ReadMembership,
    ReadMembershipColumn,
    ReadMembershipJoin,
    ReadTable,
)
from core.query.spec import (
    ColumnRef,
    Dimension,
    InnerQuery,
    Measure,
    Membership,
    MembershipBridge,
    QuerySpec,
)


def _table(scope: DataScope, table: object) -> bool:
    return isinstance(table, str) and bool(table) and reads_within(scope, [table], [])


def _column(scope: DataScope, table: object, column: object) -> bool:
    return (
        _table(scope, table)
        and isinstance(table, str)
        and isinstance(column, str)
        and bool(column)
        and reads_within(scope, [table], [column])
    )


def _reference(scope: DataScope, ref: object) -> bool:
    return isinstance(ref, ReadMembershipColumn) and _column(scope, ref.table, ref.column)


def _join(scope: DataScope, join: object) -> bool:
    if (
        not isinstance(join, ReadMembershipJoin)
        or not isinstance(join.id, str)
        or not join.id
        or not isinstance(join.child, ReadTable)
        or not isinstance(join.parent, ReadTable)
        or not _table(scope, join.child.id)
        or not _table(scope, join.parent.id)
        or not isinstance(join.pairs, list)
        or not join.pairs
        or not isinstance(join.parent_conditions, list)
    ):
        return False
    for pair in join.pairs:
        if (
            not isinstance(pair, tuple)
            or len(pair) != 2
            or not _column(scope, join.child.id, pair[0])
            or not _column(scope, join.parent.id, pair[1])
        ):
            return False
    return all(
        isinstance(condition, tuple)
        and len(condition) == 2
        and _column(scope, join.parent.id, condition[0])
        for condition in join.parent_conditions
    )


def _readable(member: object, scope: DataScope) -> bool:
    if (
        not isinstance(member, ReadMembership)
        or type(member.version) is not int
        or member.version != 1
        or member.time_basis != "current"
        or member.null_policy != "keep"
        or member.non_additive is not True
        or member.distinct_pairs is not True
        or not all(_reference(scope, ref) for ref in (member.fact, member.entity, member.category))
        or not isinstance(member.bridge, ReadTable)
        or not _table(scope, member.bridge.id)
        or not isinstance(member.fact_path, list)
        or not all(_join(scope, join) for join in member.fact_path)
        or not _join(scope, member.entity_join)
        or not _join(scope, member.category_join)
    ):
        return False
    if member.category_name is not None and (
        not _reference(scope, member.category_name)
        or member.category_name.table != member.category.table
    ):
        return False
    here = member.fact.table
    for join in member.fact_path:
        if join.child.id != here:
            return False
        here = join.parent.id
    return (
        here == member.entity.table
        and member.entity_join.child.id == member.bridge.id
        and member.category_join.child.id == member.bridge.id
        and member.entity_join.parent.id == member.entity.table
        and member.category_join.parent.id == member.category.table
    )


def _dimensions(spec: object) -> list[Dimension] | None:
    if spec is None:
        return []
    if (
        not isinstance(spec, QuerySpec)
        or not isinstance(spec.dimensions, list)
        or (
            spec.over is not None
            and (
                not isinstance(spec.over, InnerQuery) or not isinstance(spec.over.dimensions, list)
            )
        )
    ):
        return None
    dimensions = [*spec.dimensions, *(spec.over.dimensions if spec.over else [])]
    if any(not isinstance(dimension, Dimension) for dimension in dimensions):
        return None
    return [dimension for dimension in dimensions if dimension.membership is not None]


def _same_reading(spec: QuerySpec, dimensions: list[Dimension], read: ReadMembership) -> bool:
    if (
        spec.over is not None
        or len(spec.dimensions) != 1
        or len(dimensions) != 1
        or not isinstance(spec.measures, list)
        or len(spec.measures) != 1
    ):
        return False
    dimension, measure = dimensions[0], spec.measures[0]
    member = dimension.membership
    if (
        not isinstance(member, Membership)
        or not isinstance(member.entity, ColumnRef)
        or not isinstance(member.bridge, MembershipBridge)
        or not isinstance(measure, Measure)
    ):
        return False
    return (
        not dimension.via
        and type(member.version) is int
        and member.version == read.version
        and member.time_basis == read.time_basis
        and member.null_policy == read.null_policy
        and (dimension.table, dimension.column) == (read.category.table, read.category.column)
        and (member.entity.table, member.entity.column) == (read.entity.table, read.entity.column)
        and member.entity.via == [join.id for join in read.fact_path]
        and member.bridge.table == read.bridge.id
        and member.bridge.entity_join == read.entity_join.id
        and member.bridge.category_join == read.category_join.id
        and measure.table in (None, read.fact.table)
        and measure.column in (None, read.fact.column)
        and measure.aggregation in (None, "count_distinct")
    )


def projected(answer: Answer, scope: DataScope) -> Answer:
    """No partial membership removal may leave a spec that now means a normal join.

    Read's companion tables and joins carry the same endpoint labels. Drop the whole
    reading if its membership is unreadable, rather than leave those references behind.
    Legacy answers without membership are not upgraded or reconstructed here.
    """
    read = answer.read
    member = read.membership if isinstance(read, Read) else None
    dimensions = _dimensions(answer.spec)
    if member is None and dimensions == []:
        return answer
    safe_read = _readable(member, scope)
    safe_spec = (
        safe_read
        and isinstance(member, ReadMembership)
        and isinstance(answer.spec, QuerySpec)
        and dimensions is not None
        and _same_reading(answer.spec, dimensions, member)
    )
    update: dict[str, object] = {}
    if not safe_read:
        update["read"] = None
    if not safe_spec:
        update.update(spec=None, estimate=None)
    return answer.model_copy(update=update) if update else answer
