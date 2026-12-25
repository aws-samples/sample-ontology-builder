"""Prove a default order from one direct SQL output scope, never from returned values."""

from dataclasses import dataclass

import sqlglot
from sqlglot import exp

from core.knowledge.identifiers import physical_ids
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.result_types import proven_temporal_output
from core.query.result_window import (
    ORDER_UNPROVED,
    ORDER_UNPROVED_MESSAGE,
    ResultOrder,
    TimeAxisUnproved,
    WindowedSql,
    apply_window,
    authored_slice,
    canonical_sql_hash,
)

UNVERIFIED = ORDER_UNPROVED
PUBLIC_MESSAGE = ORDER_UNPROVED_MESSAGE


class UnprovedOrder(ValueError):
    """A static reason code, safe to count without retaining query text or values."""


@dataclass(frozen=True)
class _Table:
    alias: str
    table: TableKnowledge


def _bare(expression: exp.Expr) -> exp.Expr:
    while isinstance(expression, exp.Alias | exp.Paren):
        expression = expression.this
    return expression


def _number(expression: exp.Expr) -> bool:
    value = _bare(expression)
    if isinstance(value, exp.Neg):
        return _number(value.this)
    return isinstance(value, exp.Literal) and value.is_number


def _measure(expression: exp.Expr) -> bool:
    value = _bare(expression)
    if isinstance(value, exp.Count | exp.Sum | exp.Avg | exp.Min | exp.Max):
        return not any(isinstance(n, exp.Query | exp.Window) for n in value.walk())
    if isinstance(value, exp.Neg):
        return _measure(value.this)
    if isinstance(value, exp.Mul | exp.Div | exp.Add | exp.Sub):
        return (_measure(value.this) and _number(value.expression)) or (
            _number(value.this) and _measure(value.expression)
        )
    return False


def _constant(expression: exp.Expr) -> bool:
    value = _bare(expression)
    return isinstance(value, exp.Literal | exp.Boolean | exp.Null) or _number(value)


def _one_row(query: exp.Select) -> bool:
    if query.args.get("group") is not None or query.args.get("qualify") is not None:
        return False
    values = [_bare(p) for p in query.expressions]
    if not query.args.get("from_") and not query.args.get("joins"):
        return all(_constant(value) for value in values)
    return any(_measure(value) for value in values) and all(
        _measure(value) or _constant(value) for value in values
    )


def _tables(query: exp.Select, snapshot: KnowledgeSnapshot) -> dict[str, _Table]:
    source = query.args.get("from_")
    if source is None:
        raise UnprovedOrder("source_scope")
    nodes = [source.this, *(join.this for join in query.args.get("joins", []))]
    physical = physical_ids(snapshot)
    tables = {table.id: table for table in snapshot.tables}
    found = {}
    for node in nodes:
        if not isinstance(node, exp.Table) or not node.db or node.catalog:
            raise UnprovedOrder("source_scope")
        ident = physical.get(f"{node.db}.{node.name}".lower())
        alias = node.alias_or_name.casefold()
        if ident is None or ident not in tables or not alias or alias in found:
            raise UnprovedOrder("source_scope")
        found[alias] = _Table(alias, tables[ident])
    return found


def _column(column: exp.Column, tables: dict[str, _Table]) -> tuple[_Table, ColumnKnowledge]:
    choices = (
        [tables[column.table.casefold()]]
        if column.table.casefold() in tables
        else []
        if column.table
        else list(tables.values())
    )
    matches = [
        (table, known)
        for table in choices
        for known in table.table.columns
        if known.name.casefold() == column.name.casefold()
    ]
    if len(matches) != 1:
        raise UnprovedOrder("column_scope")
    return matches[0]


def _normalized(expression: exp.Expr, tables: dict[str, _Table]) -> str:
    def replace(node: exp.Expr) -> exp.Expr:
        if isinstance(node, exp.Column):
            table, column = _column(node, tables)
            return exp.column(column.name.casefold(), table=table.alias, quoted=True)
        return node

    return _bare(expression).transform(replace).sql(dialect="trino", comments=False)


def _kind(expression: exp.Expr, tables: dict[str, _Table]) -> str | None:
    value = _bare(expression)
    if isinstance(value, exp.Column):
        _, column = _column(value, tables)
        kind = column.type.lower().strip()
        if kind.startswith(("date", "timestamp")):
            return None  # The shared temporal lineage proof is authoritative.
        return (
            "scalar"
            if kind.startswith(
                (
                    "bool",
                    "tinyint",
                    "smallint",
                    "int",
                    "bigint",
                    "decimal",
                    "numeric",
                    "real",
                    "float",
                    "double",
                    "varchar",
                    "char",
                    "string",
                )
            )
            else None
        )
    return None


def _group_value(
    value: exp.Expr, outputs: dict[str, exp.Expr], tables: dict[str, _Table]
) -> exp.Expr:
    if isinstance(value, exp.Literal) and value.is_int:
        position = int(value.this)
        if not 1 <= position <= len(outputs):
            raise UnprovedOrder("group_ordinal")
        return list(outputs.values())[position - 1]
    if isinstance(value, exp.Column) and not value.table:
        named = [v for name, v in outputs.items() if name.casefold() == value.name.casefold()]
        try:
            _column(value, tables)
        except UnprovedOrder:
            if len(named) == 1:
                return named[0]
            raise
        if named and _normalized(named[0], tables) != _normalized(value, tables):
            raise UnprovedOrder("group_alias_collision")
    return value


def prove_order(
    sql: str, snapshot: KnowledgeSnapshot, *, time_axis: str | None = None
) -> ResultOrder | None:
    """None preserves a written order or a proven at-most-one-row result.

    Other unsupported unordered shapes request an explicit order; they never execute
    an arbitrary capped subset as a successful answer.
    """
    statements = [s for s in sqlglot.parse(sql, dialect="trino") if s is not None]
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise UnprovedOrder("query_shape")
    query = statements[0]
    if query.args.get("order") is not None:
        # The order a query writes stands, and no window of the host's is put over it: a time
        # axis named beside it asks for nothing, so nothing is refused for its proof.
        return None
    sliced = authored_slice(sql) or any(query.args.get(k) is not None for k in ("limit", "offset"))
    try:
        if not isinstance(query, exp.Select):
            raise UnprovedOrder("final_select")
        if time_axis is None and _one_row(query):
            return None
        if time_axis is None and sliced:
            raise UnprovedOrder("authored_slice_without_order")
        order, temporal = _group_order(query, snapshot)
    except UnprovedOrder as error:
        if time_axis is not None:
            raise TimeAxisUnproved(str(error)) from error
        raise
    if time_axis is not None and time_axis not in temporal:
        raise TimeAxisUnproved("axis_not_a_temporal_group_output")
    if sliced:
        raise UnprovedOrder("authored_slice_without_order")
    return ResultOrder(order.group_columns, order.measure_column, time_axis)


def _group_order(
    query: exp.Select, snapshot: KnowledgeSnapshot
) -> tuple[ResultOrder, frozenset[str]]:
    """Group structure and comparable types, independent of temporal intent."""
    group = query.args.get("group")
    if not isinstance(group, exp.Group) or not group.expressions:
        raise UnprovedOrder("ungrouped_rows")
    if any(v for k, v in group.args.items() if k != "expressions"):
        raise UnprovedOrder("grouping_sets")
    if query.args.get("having") is not None or query.args.get("qualify") is not None:
        raise UnprovedOrder("post_group_filter")
    if any(isinstance(n, exp.Window | exp.Query) for p in query.expressions for n in p.walk()):
        raise UnprovedOrder("projection_scope")
    names = [p.alias_or_name for p in query.expressions]
    if not all(names) or len({name.casefold() for name in names}) != len(names):
        raise UnprovedOrder("output_names")
    tables = _tables(query, snapshot)
    outputs = {name: _bare(value) for name, value in zip(names, query.expressions, strict=True)}
    keys = [_group_value(value, outputs, tables) for value in group.expressions]
    normalized_keys = [_normalized(value, tables) for value in keys]
    if len(set(normalized_keys)) != len(normalized_keys):
        raise UnprovedOrder("duplicate_group")
    groups, measures, times, covered = [], [], [], set()
    for name, value in outputs.items():
        normalized = _normalized(value, tables)
        if normalized in normalized_keys:
            if normalized in covered:
                raise UnprovedOrder("duplicate_group_projection")
            kind = "time" if proven_temporal_output(query, name, snapshot) else _kind(value, tables)
            if kind is None:
                raise UnprovedOrder("group_type")
            covered.add(normalized)
            groups.append(name)
            if kind == "time":
                times.append(name)
        elif _measure(value):
            measures.append(name)
        else:
            raise UnprovedOrder("non_group_projection")
    if covered != set(normalized_keys) or not measures:
        raise UnprovedOrder("incomplete_group_projection")
    return ResultOrder(tuple(groups), measures[0]), frozenset(times)


def direct_window(
    sql: str, snapshot: KnowledgeSnapshot, *, time_axis: str | None = None
) -> WindowedSql | None:
    order = prove_order(sql, snapshot, time_axis=time_axis)
    return apply_window(sql, order) if order is not None else None


def calculation_hash(sql: str) -> str:
    """Only top-level ORDER BY may change in an ordering-only repair."""
    query = sqlglot.parse_one(sql, dialect="trino")
    query.set("order", None)
    return canonical_sql_hash(query.sql(dialect="trino", comments=False))
