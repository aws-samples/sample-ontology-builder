"""SQL for a single metric over its own table: enough to prove it compiles and runs.

The query engine builds richer SQL (dimensions, joins, periods) from QuerySpecs;
this is the check the analysis runs before publishing a metric.
"""

import re

from knoria_core.analysis.profile import ident, literal
from knoria_core.knowledge.model import (
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)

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


AGGREGATES = {
    "sum": "sum({})",
    "avg": "avg({})",
    "min": "min({})",
    "max": "max({})",
    "count": "count({})",
    "count_distinct": "count(DISTINCT {})",
    # Medians and percentiles. Athena's default accuracy drifts between runs and can be
    # far off on skewed values; at 0.0001 (weight 1 each) it gives the rank's own value.
    "median": "approx_percentile({}, 1, 0.5, 0.0001)",
    "p90": "approx_percentile({}, 1, 0.9, 0.0001)",
    "p95": "approx_percentile({}, 1, 0.95, 0.0001)",
    "p99": "approx_percentile({}, 1, 0.99, 0.0001)",
}


def condition_sql(
    table: TableKnowledge, column: str, op: str, value: str | list[str], ref: str | None = None
) -> str:
    """`ref` is how the query names the column (e.g. `t0."guid"`); default its bare name."""
    kind = column_type(table, column)
    target = ref or ident(column)
    if op in {"is null", "is not null"}:
        return f"{target} {op.upper()}"
    if op == "between":
        values = value if isinstance(value, list) else [value]
        if len(values) != 2:
            raise LiteralError("between needs two values, low and high")
        low, high = (typed_literal(kind, v) for v in values)
        return f"{target} BETWEEN {low} AND {high}"
    if op in {"like", "not like"}:
        single = value[0] if isinstance(value, list) else value
        return f"CAST({target} AS VARCHAR) {op.upper()} {literal(single)}"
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


def _excludes(table: TableKnowledge) -> bool:
    return any(c.excludes_rows_when is not None for c in table.columns)


def _names_one_row(table: TableKnowledge, columns: list[str]) -> bool:
    """Whether these columns pick one row of the table's newest partition."""
    key = set(table.key_columns) - set(table.temporal_partition_keys)
    held = set(columns)
    return bool(table.key_verified and key and key <= held) or any(
        set(s) <= held for s in table.unique_sets
    )


def inherited_exclusions(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> list[JoinKnowledge]:
    """Joins through which the table's rows belong to what another table excludes.

    A table that marks its own excluded rows has said which ones; one that does not
    (an item log keyed by user) loses the rows of the users its user table excludes.
    Several tables naming the same key say it once: the one holding most of the rows.
    """
    if _excludes(table):
        return []
    tables = {t.id: t for t in snapshot.tables}
    candidates = [
        join
        for join in snapshot.joins
        if join.child_table == table.id
        and not join.parent_conditions
        and join.parent_table in tables
        and _excludes(tables[join.parent_table])
        and _names_one_row(tables[join.parent_table], [p for _, p in join.pairs])
    ]
    by_key: dict[tuple[str, ...], JoinKnowledge] = {}
    for join in sorted(candidates, key=lambda j: (-(j.coverage or 0), j.id)):
        by_key.setdefault(tuple(sorted(c for c, _ in join.pairs)), join)
    return sorted(by_key.values(), key=lambda j: j.id)


def inherited_exclusion_sql(
    snapshot: KnowledgeSnapshot, table: TableKnowledge, alias: str
) -> list[str]:
    """One NOT EXISTS per inherited exclusion; `alias` names the table in the outer query.

    A daily parent is read on the child row's own day when the join is aligned by date,
    otherwise on its newest partition, as the join itself would be.
    """
    conditions = []
    for index, join in enumerate(inherited_exclusions(snapshot, table)):
        parent = snapshot.table(join.parent_table)
        inner = f"x{index}"
        on = [f"{inner}.{ident(p)} = {alias}.{ident(c)}" for c, p in join.pairs]
        if join.aligned_on:
            day_child, day_parent = join.aligned_on
            on.append(
                f"CAST({inner}.{ident(day_parent)} AS VARCHAR) = "
                f"CAST({alias}.{ident(day_child)} AS VARCHAR)"
            )
        else:
            on += [
                f"{inner}.{ident(k)} = {typed_literal(column_type(parent, k), v)}"
                for k, v in parent.latest_partition.items()
            ]
        flagged = " OR ".join(
            condition_sql(parent, c.name, "=", c.excludes_rows_when, ref=f"{inner}.{ident(c.name)}")
            for c in parent.columns
            if c.excludes_rows_when is not None
        )
        conditions.append(
            f"NOT EXISTS (SELECT 1 FROM {ident(parent.database)}.{ident(parent.name)} {inner} "
            f"WHERE {' AND '.join(on)} AND ({flagged}))"
        )
    return conditions


def _aggregate(table: TableKnowledge, metric: MetricKnowledge) -> str:
    """The metric's value with its filters inside the aggregate, so each side of a ratio
    keeps its own."""
    target = ident(metric.target_column) if metric.target_column else "*"
    if not metric.filters:
        return AGGREGATES[metric.aggregation].format(target)
    conditions = " AND ".join(condition_sql(table, f.column, f.op, f.value) for f in metric.filters)
    value = target if target != "*" else "1"
    return AGGREGATES[metric.aggregation].format(f"CASE WHEN {conditions} THEN {value} END")


def metric_sql(snapshot: KnowledgeSnapshot, metric: MetricKnowledge) -> str:
    table = snapshot.table(metric.table)
    denominator = (
        next(m for m in snapshot.metrics if m.id == metric.divide_by) if metric.divide_by else None
    )
    if denominator and denominator.table != metric.table:
        # A ratio of two tables' figures (revenue over ad spend): each read on its own.
        above = metric_sql(snapshot, metric.model_copy(update={"divide_by": None}))
        below = metric_sql(snapshot, denominator)
        return f"SELECT CAST(({above}) AS DOUBLE) / nullif(({below}), 0) AS value"
    if denominator:
        expression = (
            f"CAST({_aggregate(table, metric)} AS DOUBLE)"
            f" / nullif({_aggregate(table, denominator)}, 0)"
        )
        where = []
    else:
        target = ident(metric.target_column) if metric.target_column else "*"
        expression = AGGREGATES[metric.aggregation].format(target)
        where = [condition_sql(table, f.column, f.op, f.value) for f in metric.filters]
    where += [*exclusion_sql(table), *partition_sql(table)]
    inherited = inherited_exclusion_sql(snapshot, table, "t0")
    where += inherited
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    # Named only when a subquery must tell the table's columns from its parent's.
    named = " t0" if inherited else ""
    return (
        f"SELECT {expression} AS value FROM {ident(table.database)}.{ident(table.name)}"
        f"{named}{clause}"
    )
