"""A query over another: the inner one computed first (each player's total), its rows
aggregated again by the outer one (the median of those totals by country, how many
players fall in each range of them).

The inner query compiles as any question does, the knowledge's joins, periods and
rules and all; the outer one reads only its columns: d0, d1… for its dimensions and
m0, m1… for its measures.
"""

import re
from collections.abc import Callable

from sqlglot import exp

from knoria_core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from knoria_core.knowledge.sql import LiteralError, aggregate, condition
from knoria_core.query.compiler.dates import bucket
from knoria_core.query.compiler.empty import ADDING, had_none, period_covered, when_empty
from knoria_core.query.compiler.knowledge import metric_of
from knoria_core.query.compiler.order import finished
from knoria_core.query.compiler.result import Compiled, CompileError, refused_value
from knoria_core.query.compiler.single import bins, kept_by, numbers_only
from knoria_core.query.notes import note
from knoria_core.query.spec import InnerQuery, QuerySpec
from knoria_core.sqltree import Names, aliased, all_of, fragment, number, subquery
from knoria_core.sqltree import column as col

_OUTPUT = re.compile(r"^(d|m)(\d+)$")

# The inner spec -> its query and what it says.
Inner = Callable[[QuerySpec], tuple[exp.Select, Compiled]]


def inner_kind(snapshot: KnowledgeSnapshot, over: InnerQuery, column: str) -> str:
    """The type of an inner output (d…, m…) as the outer question reads it."""
    prefix, index = column[0], int(column[1:])
    if prefix == "m":
        measure = over.measures[index]
        if (
            measure.aggregation in {"first", "last", "min", "max"}
            and measure.table
            and measure.column
        ):
            # A row's own value (a first purchase's kind, a first day), typed as its column.
            table = snapshot.table(measure.table)
            return next((c.type for c in table.columns if c.name == measure.column), "string")
        return "double"
    inner_dimension = over.dimensions[index]
    if inner_dimension.time_grain:
        return "date"
    table = snapshot.table(inner_dimension.table)
    return next((c.type for c in table.columns if c.name == inner_dimension.column), "string")


def over_query(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, names: Names, inner: Inner, *, part: bool = False
) -> tuple[exp.Select, Compiled]:
    """`part`: figures derived from these after (a share, a difference) rank and limit
    the whole; left unordered and unlimited here."""
    over = spec.over
    assert over is not None
    if any(m.derive for m in over.measures):
        raise CompileError("over.measures")
    if not over.measures:
        raise CompileError("over.measures")
    unsupported = [
        what
        for what, used in (
            (
                "행 단위 계산",
                any(m.derive or m.period_shift or m.window or m.between for m in spec.measures),
            ),
            (
                "다른 테이블 유무",
                bool(spec.rows_in) or any(d.rows_in for d in spec.dimensions),
            ),
            ("상대 기간", bool(spec.windows)),
        )
        if used
    ]
    if unsupported:
        raise CompileError("over.fields_unsupported", fields=", ".join(unsupported))
    if spec.period and over.period and spec.period != over.period:
        raise CompileError("over.period")
    inner_spec = QuerySpec(
        answerable=True,
        measures=over.measures,
        dimensions=over.dimensions,
        filters=over.filters,
        # The question's period is the rows' the inner query reads.
        period=over.period or spec.period,
        windows=over.windows,
        rows_in=over.rows_in,
    )
    rows_query, said = inner(inner_spec)

    def output(column: str, what: str) -> tuple[str, int]:
        found = _OUTPUT.match(column or "")
        limit = len(over.dimensions) if found and found[1] == "d" else len(over.measures)
        if not found or int(found[2]) >= limit:
            # misnamed_over_columns refused it before: an inner column named past the
            # inner's own is the compiler's mistake, never a refusal.
            raise AssertionError(f"over.{column}: past the inner query's columns")
        return found[1], int(found[2])

    # The inner rows as a table, for typed conditions on them.
    def kind(column: str) -> str:
        output(column, column)
        return inner_kind(snapshot, over, column)

    # The inner rows cover the inner period where every table they are counted from does.
    covered = all(
        period_covered(
            snapshot, (m.table if (m := metric_of(snapshot, x)) else x.table), inner_spec.period
        )
        for x in over.measures
    )
    alias = names("q")
    select: list[exp.Expression] = []
    group: list[int] = []
    name_columns: dict[str, str] = {}
    code_columns: dict[str, str] = {}
    order: exp.Ordered | None = None
    # The output position of the dimension the rows read along in time, if any.
    time_at: int | None = None
    buckets: list[exp.Expression] = []
    for index, dimension in enumerate(spec.dimensions):
        prefix, source = output(dimension.column, dimension.label)
        ref: exp.Expression = col(alias, dimension.column)
        if dimension.bins:
            order = order or exp.Ordered(this=fragment("min(:r)", r=ref))
            ref = bins(ref, dimension.bins)
        if dimension.time_grain:
            # An inner figure that is a day (each subject's first day), by day, week, month.
            day = fragment("try(date(substr(CAST(:r AS VARCHAR), 1, 10)))", r=ref)
            ref = bucket(dimension.time_grain, day)
            buckets.append(ref)
        select.append(aliased(ref, f"d{index}"))
        group.append(len(select))
        if dimension.time_grain and order is None and time_at is None:
            time_at = len(select)
        if prefix == "m" or dimension.bins or dimension.time_grain:
            continue
        inner_name = f"d{source}"
        if inner_name in said.name_columns:
            select.append(aliased(col(alias, f"{inner_name}_name"), f"d{index}_name"))
            group.append(len(select))
            name_columns[f"d{index}"] = said.name_columns[inner_name]
        elif inner_name in said.code_columns:
            code_columns[f"d{index}"] = said.code_columns[inner_name]
        if over.dimensions[source].time_grain and order is None and time_at is None:
            time_at = len(select) - (1 if inner_name in said.name_columns else 0)
    rows = TableKnowledge(
        id="over",
        source_id="",
        database="",
        name="over",
        columns=[
            *(
                ColumnKnowledge(name=f"d{i}", type=kind(f"d{i}"), role="dimension")
                for i in range(len(over.dimensions))
            ),
            *(
                ColumnKnowledge(name=f"m{i}", type=kind(f"m{i}"), role="measure")
                for i in range(len(over.measures))
            ),
        ],
    )

    def typed_condition(c) -> exp.Expression:
        try:
            return condition(rows, c.column, c.op, c.value, ref=col(alias, c.column))
        except LiteralError as error:
            raise refused_value(error) from error

    for index, measure in enumerate(spec.measures):
        if measure.metric or measure.aggregation is None:
            raise CompileError("over.aggregation", measure=measure.label)
        target: exp.Expression | None = None
        if measure.column:
            output(measure.column, measure.label)
            numbers_only(measure, rows)
            target = col(alias, measure.column)
        kept: list[exp.Expression] = []
        if measure.filters:
            # Only the rows this measure keeps (those above a line: the numerator of a share).
            for c in measure.filters:
                output(c.column, measure.label)
            kept = [typed_condition(c) for c in measure.filters]
            target = kept_by(kept, target)
        if measure.aggregation in {"first", "last"}:
            if not measure.column or not measure.by:
                raise CompileError(
                    "measure.by", measure=measure.label, aggregation=measure.aggregation
                )
            output(measure.by, measure.label)
            picked = "min_by(:v, :o)" if measure.aggregation == "first" else "max_by(:v, :o)"
            value = fragment(picked, v=target, o=col(alias, measure.by))
        else:
            value = aggregate(measure.aggregation, target)
            value = _when_empty(measure.aggregation, value, kept, covered, buckets)
        select.append(aliased(value, f"m{index}"))

    where = []
    for c in spec.filters:
        output(c.column, c.column)
        where.append(typed_condition(c))

    query = exp.Select(expressions=select).from_(subquery(rows_query, alias))
    kept = all_of(where)
    if kept is not None:
        query = query.where(kept)
    if group:
        query = query.group_by(*(number(p) for p in group))
    if not part:
        query = finished(
            query,
            spec,
            names,
            rank=len(select) - len(spec.measures) + 1 if spec.measures else None,
            time=time_at,
            fallback=[order] if order is not None else None,
        )
    twice = note(
        "over.twice",
        by=", ".join(d.label for d in over.dimensions) or note("all"),
        measures=", ".join(m.label for m in over.measures),
    )
    # Whom the statistic over the inner rows counts: the subjects its figures count.
    population = (
        [
            note(
                "over.population",
                by=", ".join(d.label for d in over.dimensions),
                measures=", ".join(m.label for m in over.measures),
            )
        ]
        if over.dimensions
        else []
    )
    return query, Compiled(
        sql="",
        base_table=said.base_table,
        notes=[twice, *population, *said.notes],
        code_columns=code_columns,
        name_columns=name_columns,
        points=said.points,
    )


def _when_empty(
    aggregation: str,
    value: exp.Expression,
    kept: list[exp.Expression],
    covered: bool,
    buckets: list[exp.Expression],
) -> exp.Expression:
    """The outer figure of a group of no inner rows it counts, as every path has it."""
    if aggregation not in ADDING:
        return value
    known = all_of([exp.not_(exp.Is(this=b.copy(), expression=exp.Null())) for b in buckets])
    if covered and known is None and aggregation != "sum":
        return value
    rows = aggregate("count", kept_by(kept, None)) if kept else fragment("count(*)")
    return when_empty(value, True, known if covered else exp.false(), had_none(rows))
