"""SQL for a single metric over its own table: enough to prove it compiles and runs.

The query engine builds richer SQL (dimensions, joins, periods) from QuerySpecs;
this is the check the analysis runs before publishing a metric.
"""

import re

from knoria_core.analysis.profile import ident, literal
from knoria_core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TableKnowledge

_NUMERIC = re.compile(r"^(tinyint|smallint|int|integer|bigint|float|real|double|decimal)")
_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


class LiteralError(ValueError):
    """A value that does not fit its column's type; it is reported, never coerced."""


def typed_literal(column_type: str, value: str) -> str:
    kind = column_type.lower()
    if _NUMERIC.match(kind):
        if not _NUMBER.match(value.strip()):
            raise LiteralError(f"{value!r} is not a number for a {column_type} column")
        return value.strip()
    if kind.startswith("boolean"):
        if value.lower() not in {"true", "false"}:
            raise LiteralError(f"{value!r} is not a boolean")
        return value.lower()
    if kind.startswith("date"):
        return f"DATE {literal(value)}"
    if kind.startswith("timestamp"):
        return f"TIMESTAMP {literal(value)}"
    return literal(value)


def column_type(table: TableKnowledge, column: str) -> str:
    return next((c.type for c in table.columns if c.name == column), "string")


_AGGREGATES = {
    "sum": "sum({})",
    "avg": "avg({})",
    "min": "min({})",
    "max": "max({})",
    "count": "count({})",
    "count_distinct": "count(DISTINCT {})",
}


def condition_sql(
    table: TableKnowledge, column: str, op: str, value: str | list[str], ref: str | None = None
) -> str:
    """`ref` is how the query names the column (e.g. `t0."guid"`); default its bare name."""
    kind = column_type(table, column)
    target = ref or ident(column)
    if op in {"in", "not in"}:
        values = value if isinstance(value, list) else [value]
        rendered = ", ".join(typed_literal(kind, v) for v in values)
        return f"{target} {op.upper()} ({rendered})"
    single = value[0] if isinstance(value, list) else value
    return f"{target} {op} {typed_literal(kind, single)}"


def partition_sql(table: TableKnowledge) -> list[str]:
    return [
        f"{ident(k)} = {typed_literal(column_type(table, k), v)}"
        for k, v in table.latest_partition.items()
    ]


def exclusion_sql(table: TableKnowledge, alias: str | None = None) -> list[str]:
    """The table's rule for rows that no figure counts. Unmarked (NULL) rows stay in."""
    conditions = []
    for column in table.columns:
        if column.excludes_rows_when is None:
            continue
        ref = f"{alias}.{ident(column.name)}" if alias else ident(column.name)
        kept = condition_sql(table, column.name, "!=", column.excludes_rows_when, ref=ref)
        conditions.append(f"({ref} IS NULL OR {kept})")
    return conditions


def _aggregate(table: TableKnowledge, metric: MetricKnowledge) -> str:
    """The metric's value with its filters inside the aggregate, so each side of a ratio
    keeps its own."""
    target = ident(metric.target_column) if metric.target_column else "*"
    if not metric.filters:
        return _AGGREGATES[metric.aggregation].format(target)
    conditions = " AND ".join(condition_sql(table, f.column, f.op, f.value) for f in metric.filters)
    value = target if target != "*" else "1"
    return _AGGREGATES[metric.aggregation].format(f"CASE WHEN {conditions} THEN {value} END")


def metric_sql(snapshot: KnowledgeSnapshot, metric: MetricKnowledge) -> str:
    table = snapshot.table(metric.table)
    if metric.divide_by:
        denominator = next(m for m in snapshot.metrics if m.id == metric.divide_by)
        expression = (
            f"CAST({_aggregate(table, metric)} AS DOUBLE)"
            f" / nullif({_aggregate(table, denominator)}, 0)"
        )
        where = []
    else:
        target = ident(metric.target_column) if metric.target_column else "*"
        expression = _AGGREGATES[metric.aggregation].format(target)
        where = [condition_sql(table, f.column, f.op, f.value) for f in metric.filters]
    where += [*exclusion_sql(table), *partition_sql(table)]
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    return f"SELECT {expression} AS value FROM {ident(table.database)}.{ident(table.name)}{clause}"
