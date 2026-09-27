"""SQL over one table's knowledge, as sqlglot expressions (knoria_core.sqltree): typed
values, conditions, the newest partition, the rows no figure counts, and a single
metric over its own table, enough to prove it compiles and runs.

The query engine builds richer SQL (dimensions, joins, periods) from QuerySpecs out of
these; the analysis runs the metric's SQL before publishing it.
"""

import re
from dataclasses import dataclass, replace

from sqlglot import exp

from knoria_core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from knoria_core.sqltree import Names, all_of, any_of, cast, fragment, number, render, string
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref

_NUMERIC = re.compile(r"^(tinyint|smallint|int|integer|bigint|float|real|double|decimal)")
_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


class LiteralError(ValueError):
    """A value that does not fit its column's type; it is reported, never coerced."""


class NoValueError(LiteralError):
    """A condition on a list of no values: it would compare with nothing."""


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
    known: ColumnKnowledge | None = None,
) -> exp.Expression:
    """`ref` is how the query names the column (t0."guid"); default its bare name.
    `known`: the column itself, when the table as the person sees it leaves it out.

    `!=`, `not in` and `not like` are the rows `=`, `in` and `like` leave: a row without
    a value is not the value, so it is kept, and a condition with its opposite is every
    row (as a table's rule keeps its unmarked rows)."""
    kind = known.type if known is not None else column_type(table, column)
    target = (ref or col(None, column)).copy()
    values = value if isinstance(value, list) else [value]
    if op == "is null":
        return exp.Is(this=target, expression=exp.Null())
    if op == "is not null":
        return exp.not_(exp.Is(this=target, expression=exp.Null()))
    if not values:
        raise NoValueError(f"{op} {column} needs a value")
    if op in NEGATIVE:
        found = condition(table, column, NEGATIVE[op], value, ref, known)
        left = (
            exp.NEQ(this=found.this, expression=found.expression)
            if isinstance(found, exp.EQ)
            else exp.not_(found)
        )
        return exp.paren(exp.or_(exp.Is(this=target, expression=exp.Null()), left))
    if op == "between":
        if len(values) != 2:
            raise LiteralError("between needs two values, low and high")
        low, high = (typed(kind, v) for v in values)
        return exp.Between(this=target, low=low, high=high)
    if op == "like":
        return exp.Like(this=cast(target, "VARCHAR"), expression=string(values[0]))
    if op in {"=", "in"} and (op == "in" or len(values) > 1):
        # Equal to one of several values: the values listed, all of them.
        return exp.In(this=target, expressions=[typed(kind, v) for v in values])
    compare = {"=": exp.EQ, ">": exp.GT, ">=": exp.GTE, "<": exp.LT, "<=": exp.LTE}
    if op not in compare:
        raise LiteralError(f"unknown operator {op!r}")
    return compare[op](this=target, expression=typed(kind, values[0]))


# The conditions that are the rows another leaves, a row without a value among them.
NEGATIVE = {"!=": "=", "not in": "in", "not like": "like"}


def newest_partition(table: TableKnowledge, alias: str | None = None) -> list[exp.Expression]:
    """The table's newest partition, pinned."""
    return [
        exp.EQ(this=col(alias, k), expression=typed(column_type(table, k), v))
        for k, v in table.latest_partition.items()
    ]


@dataclass(frozen=True)
class Inherited:
    """The rows of a table that belong to what its parent excludes (through `join`): the
    rows the parent marks, and those of what the parent inherits in turn (`above`)."""

    join: JoinKnowledge
    parent: TableKnowledge
    hidden: bool = False  # the parent, a key or its marking is kept from the person
    above: tuple[Inherited, ...] = ()

    @property
    def hides(self) -> bool:
        return self.hidden or any(a.hides for a in self.above)

    def shown(self) -> Inherited:
        return replace(self, above=tuple(a.shown() for a in self.above if not a.hidden))


@dataclass(frozen=True)
class TableRules:
    """The rows no figure of a table counts: those it marks itself, and those belonging
    to what a parent table excludes. `own`: (the marking column, hidden from the person).
    """

    own: tuple[tuple[ColumnKnowledge, bool], ...] = ()
    inherited: tuple[Inherited, ...] = ()

    @property
    def hidden(self) -> bool:
        return any(h for _, h in self.own) or any(i.hides for i in self.inherited)

    def shown(self) -> TableRules:
        """Only what the person may see: what a query of theirs is checked against."""
        return TableRules(
            tuple(o for o in self.own if not o[1]),
            tuple(i.shown() for i in self.inherited if not i.hidden),
        )


def row_rules(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> TableRules:
    """The table's row rules: as worked out on the whole knowledge when `snapshot` is one
    person's view of it, else from `snapshot` itself."""
    kept = snapshot._row_rules
    if kept is not None and table.id in kept:
        return kept[table.id]
    own = tuple((c, False) for c in table.columns if c.excludes_rows_when is not None)
    return TableRules(own, _inherited(snapshot, table))


def hidden_rule_reads(snapshot: KnowledgeSnapshot) -> dict[str, tuple[str, set[str]]]:
    """Table -> (its source, the columns the row rules read that the person may not see):
    what a compiled query may read for its rules alone."""
    reads: dict[str, tuple[str, set[str]]] = {}

    def of(table: TableKnowledge) -> set[str]:
        return reads.setdefault(table.id, (table.source_id, set()))[1]

    def inherited(child_table: TableKnowledge, i: Inherited, under_hidden: bool) -> None:
        hidden = under_hidden or i.hidden
        for above in i.above:
            inherited(i.parent, above, hidden)
        if hidden:
            child = of(child_table)
            child |= {c for c, _ in i.join.pairs}
            parent = of(i.parent)
            parent |= {p for _, p in i.join.pairs}
            parent |= {c for c, _ in i.join.parent_conditions}
            parent |= {c.name for c in i.parent.columns if c.excludes_rows_when is not None}
            if i.join.aligned_on:
                child.add(i.join.aligned_on[0])
                parent.add(i.join.aligned_on[1])
            else:
                parent |= set(i.parent.latest_partition)

    for table in snapshot.tables:
        rules = row_rules(snapshot, table)
        for c, hidden in rules.own:
            if hidden:
                of(table).add(c.name)
        for i in rules.inherited:
            inherited(table, i, False)
    return reads


def without_hidden_rules(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """The same view with the rules the person cannot see left out: a query compiled on
    it reads only what they may, which is what their scope is checked against."""
    shown = snapshot.model_copy()
    shown._row_rules = {t.id: row_rules(snapshot, t).shown() for t in snapshot.tables}
    return shown


def exclusions(
    snapshot: KnowledgeSnapshot, table: TableKnowledge, alias: str | None = None
) -> list[exp.Expression]:
    """The table's rule for rows that no figure counts. Unmarked (NULL) rows stay in, as
    they do for any `!=`."""
    return [
        condition(table, c.name, "!=", c.excludes_rows_when, ref=col(alias, c.name), known=c)
        for c, _ in row_rules(snapshot, table).own
    ]


def _excludes(table: TableKnowledge) -> bool:
    return any(c.excludes_rows_when is not None for c in table.columns)


def inherited_exclusions(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> list[JoinKnowledge]:
    """Joins through which the table's rows belong to what another table excludes."""
    return [i.join for i in row_rules(snapshot, table).inherited]


def _inherited(
    snapshot: KnowledgeSnapshot, table: TableKnowledge, seen: frozenset[str] = frozenset()
) -> tuple[Inherited, ...]:
    """What the table inherits through each N:1 join: a parent's rule, and through it its
    own parents', whatever rule the table has itself (a purchase marked a refund and a
    test player's purchase are both left out). `seen`: the tables below, a cycle's end."""
    tables = {t.id: t for t in snapshot.tables}
    seen = seen | {table.id}
    found = []
    for join in sorted(snapshot.joins, key=lambda j: j.id):
        if join.child_table != table.id or join.parent_table not in tables:
            continue
        if join.parent_table in seen:
            continue
        parent = tables[join.parent_table]
        above = _inherited(snapshot, parent, seen)
        if _excludes(parent) or above:
            found.append(Inherited(join, parent, above=above))
    return tuple(found)


def inherited_exclusion_conditions(
    snapshot: KnowledgeSnapshot, table: TableKnowledge, alias: str, names: Names
) -> list[exp.Expression]:
    """One NOT EXISTS per inherited exclusion; `alias` names the table in the outer query,
    `names` the query's aliases, which each parent read inside takes one of.

    A daily parent is read on the child row's own day when the join is aligned by date,
    otherwise on its newest partition, as the join itself would be.
    """
    found = []
    for rule in row_rules(snapshot, table).inherited:
        excluded = _excluded_by(rule, alias, names)
        if excluded is not None:
            found.append(exp.not_(excluded))
    return found


def _excluded_by(rule: Inherited, alias: str, names: Names) -> exp.Expression | None:
    """Whether the row `alias` names belongs to a parent row the rule excludes: one the
    parent marks, or one belonging to what the parent inherits; None: it excludes none."""
    join, parent = rule.join, rule.parent
    inner = names("x")
    on: list[exp.Expression] = [
        exp.EQ(this=col(inner, p), expression=col(alias, c)) for c, p in join.pairs
    ]
    on += [
        exp.EQ(this=col(inner, c), expression=typed(column_type(parent, c), v))
        for c, v in join.parent_conditions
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
    flags = [
        condition(parent, c.name, "=", c.excludes_rows_when, ref=col(inner, c.name))
        for c in parent.columns
        if c.excludes_rows_when is not None
    ]
    flags += [e for above in rule.above if (e := _excluded_by(above, inner, names)) is not None]
    if not flags:
        return None
    rows = (
        exp.select("1")
        .from_(table_ref(parent.database, parent.name, inner))
        .where(all_of([*on, exp.paren(any_of(flags))]))
    )
    return exp.Exists(this=rows)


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


def metric_query(
    snapshot: KnowledgeSnapshot, metric: MetricKnowledge, names: Names | None = None
) -> exp.Query:
    names = names or Names()
    table = snapshot.table(metric.table)
    denominator = (
        next(m for m in snapshot.metrics if m.id == metric.divide_by) if metric.divide_by else None
    )
    if denominator and denominator.table != metric.table:
        # A ratio of two tables' figures (revenue over ad spend): each read on its own.
        above = metric_query(snapshot, metric.model_copy(update={"divide_by": None}), names)
        below = metric_query(snapshot, denominator, names)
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
    where += [*exclusions(snapshot, table), *newest_partition(table)]
    # Named only when a subquery must tell the table's columns from its parent's.
    alias = names("t") if row_rules(snapshot, table).inherited else None
    if alias:
        where += inherited_exclusion_conditions(snapshot, table, alias, names)
    query = exp.select(exp.alias_(value, "value")).from_(
        table_ref(table.database, table.name, alias)
    )
    kept = all_of(where)
    return query.where(kept) if kept is not None else query


def metric_sql(snapshot: KnowledgeSnapshot, metric: MetricKnowledge) -> str:
    return render(metric_query(snapshot, metric))
