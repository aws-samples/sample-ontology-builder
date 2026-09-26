"""SQL over one table's knowledge, as sqlglot expressions (knoria_core.sqltree): typed
values, conditions, the newest partition, the rows no figure counts, and a single
metric over its own table, enough to prove it compiles and runs.

The query engine builds richer SQL (dimensions, joins, periods) from QuerySpecs out of
these; the analysis runs the metric's SQL before publishing it.
"""

import re

from sqlglot import exp

from knoria_core.knowledge.model import (
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from knoria_core.sqltree import all_of, any_of, cast, fragment, number, render, string
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref

_NUMERIC = re.compile(r"^(tinyint|smallint|int|integer|bigint|float|real|double|decimal)")
_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


class LiteralError(ValueError):
    """A value that does not fit its column's type; it is reported, never coerced."""


def typed(column_type: str, value: str) -> exp.Expression:
    """`value` as a literal of the column's type, or LiteralError."""
    kind = column_type.lower()
    if _NUMERIC.match(kind):
        if not _NUMBER.match(value.strip()):
            raise LiteralError(f"{value!r} is not a number for a {column_type} column")
        return number(value.strip())
    if kind.startswith("boolean"):
        if value.lower() not in {"true", "false"}:
            raise LiteralError(f"{value!r} is not a boolean")
        return exp.Boolean(this=value.lower() == "true")
    if kind.startswith("date"):
        return cast(string(value), "DATE")
    if kind.startswith("timestamp"):
        return cast(string(value), "TIMESTAMP")
    return string(value)


def column_type(table: TableKnowledge, column: str) -> str:
    return next((c.type for c in table.columns if c.name == column), "string")


# Medians and percentiles: Athena's default accuracy drifts between runs and can be far
# off on skewed values; at 0.0001 (weight 1 each) it gives the rank's own value.
_PERCENTILES = {"median": 0.5, "p90": 0.9, "p95": 0.95, "p99": 0.99}
AGGREGATIONS = ("sum", "avg", "min", "max", "count", "count_distinct", *_PERCENTILES)


def aggregate(kind: str, target: exp.Expression | None) -> exp.Expression:
    """The aggregate `kind` of `target`; None: every row (count(*))."""
    if target is None:
        if kind != "count":
            raise LiteralError(f"{kind} needs a column")
        return fragment("count(*)")
    if kind == "count_distinct":
        return exp.Count(this=exp.Distinct(expressions=[target.copy()]))
    if kind in _PERCENTILES:
        return fragment(
            "approx_percentile(:x, 1, :p, 0.0001)", x=target, p=number(_PERCENTILES[kind])
        )
    return fragment(f"{kind}(:x)", x=target)


def condition(
    table: TableKnowledge,
    column: str,
    op: str,
    value: str | list[str],
    ref: exp.Expression | None = None,
) -> exp.Expression:
    """`ref` is how the query names the column (t0."guid"); default its bare name."""
    kind = column_type(table, column)
    target = (ref or col(None, column)).copy()
    values = value if isinstance(value, list) else [value]
    if op == "is null":
        return exp.Is(this=target, expression=exp.Null())
    if op == "is not null":
        return exp.not_(exp.Is(this=target, expression=exp.Null()))
    if op == "between":
        if len(values) != 2:
            raise LiteralError("between needs two values, low and high")
        low, high = (typed(kind, v) for v in values)
        return exp.Between(this=target, low=low, high=high)
    if op in {"like", "not like"}:
        found = exp.Like(this=cast(target, "VARCHAR"), expression=string(values[0]))
        return exp.not_(found) if op == "not like" else found
    if op in {"in", "not in"}:
        found = exp.In(this=target, expressions=[typed(kind, v) for v in values])
        return exp.not_(found) if op == "not in" else found
    compare = {"=": exp.EQ, "!=": exp.NEQ, ">": exp.GT, ">=": exp.GTE, "<": exp.LT, "<=": exp.LTE}
    if op not in compare:
        raise LiteralError(f"unknown operator {op!r}")
    return compare[op](this=target, expression=typed(kind, values[0]))


def newest_partition(table: TableKnowledge, alias: str | None = None) -> list[exp.Expression]:
    """The table's newest partition, pinned."""
    return [
        exp.EQ(this=col(alias, k), expression=typed(column_type(table, k), v))
        for k, v in table.latest_partition.items()
    ]


def exclusions(table: TableKnowledge, alias: str | None = None) -> list[exp.Expression]:
    """The table's rule for rows that no figure counts. Unmarked (NULL) rows stay in."""
    found = []
    for c in table.columns:
        if c.excludes_rows_when is None:
            continue
        ref = col(alias, c.name)
        kept = condition(table, c.name, "!=", c.excludes_rows_when, ref=ref)
        found.append(exp.paren(exp.or_(exp.Is(this=ref.copy(), expression=exp.Null()), kept)))
    return found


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


def inherited_exclusion_conditions(
    snapshot: KnowledgeSnapshot, table: TableKnowledge, alias: str
) -> list[exp.Expression]:
    """One NOT EXISTS per inherited exclusion; `alias` names the table in the outer query.

    A daily parent is read on the child row's own day when the join is aligned by date,
    otherwise on its newest partition, as the join itself would be.
    """
    found = []
    for index, join in enumerate(inherited_exclusions(snapshot, table)):
        parent = snapshot.table(join.parent_table)
        inner = f"x{index}"
        on: list[exp.Expression] = [
            exp.EQ(this=col(inner, p), expression=col(alias, c)) for c, p in join.pairs
        ]
        if join.aligned_on:
            day_child, day_parent = join.aligned_on
            on.append(
                exp.EQ(
                    this=cast(col(inner, day_parent), "VARCHAR"),
                    expression=cast(col(alias, day_child), "VARCHAR"),
                )
            )
        else:
            on += newest_partition(parent, inner)
        flagged = any_of(
            [
                condition(parent, c.name, "=", c.excludes_rows_when, ref=col(inner, c.name))
                for c in parent.columns
                if c.excludes_rows_when is not None
            ]
        )
        rows = (
            exp.select("1")
            .from_(table_ref(parent.database, parent.name, inner))
            .where(all_of([*on, exp.paren(flagged)]))
        )
        found.append(exp.not_(exp.Exists(this=rows)))
    return found


def _aggregate(table: TableKnowledge, metric: MetricKnowledge) -> exp.Expression:
    """The metric's value with its filters inside the aggregate, so each side of a ratio
    keeps its own."""
    target = col(None, metric.target_column) if metric.target_column else None
    if not metric.filters:
        return aggregate(metric.aggregation, target)
    kept = all_of([condition(table, f.column, f.op, f.value) for f in metric.filters])
    value = target or number(1)
    return aggregate(metric.aggregation, exp.Case(ifs=[exp.If(this=kept, true=value)]))


def _ratio(above: exp.Expression, below: exp.Expression) -> exp.Expression:
    return fragment("CAST(:a AS DOUBLE) / nullif(:b, 0)", a=above, b=below)


def metric_query(snapshot: KnowledgeSnapshot, metric: MetricKnowledge) -> exp.Query:
    table = snapshot.table(metric.table)
    denominator = (
        next(m for m in snapshot.metrics if m.id == metric.divide_by) if metric.divide_by else None
    )
    if denominator and denominator.table != metric.table:
        # A ratio of two tables' figures (revenue over ad spend): each read on its own.
        above = metric_query(snapshot, metric.model_copy(update={"divide_by": None}))
        below = metric_query(snapshot, denominator)
        return exp.select(
            exp.alias_(_ratio(exp.paren(above.subquery()), exp.paren(below.subquery())), "value")
        )
    if denominator:
        value = _ratio(_aggregate(table, metric), _aggregate(table, denominator))
        where: list[exp.Expression] = []
    else:
        target = col(None, metric.target_column) if metric.target_column else None
        value = aggregate(metric.aggregation, target)
        where = [condition(table, f.column, f.op, f.value) for f in metric.filters]
    where += [*exclusions(table), *newest_partition(table)]
    inherited = inherited_exclusion_conditions(snapshot, table, "t0")
    where += inherited
    # Named only when a subquery must tell the table's columns from its parent's.
    query = exp.select(exp.alias_(value, "value")).from_(
        table_ref(table.database, table.name, "t0" if inherited else None)
    )
    kept = all_of(where)
    return query.where(kept) if kept is not None else query


def metric_sql(snapshot: KnowledgeSnapshot, metric: MetricKnowledge) -> str:
    return render(metric_query(snapshot, metric))
