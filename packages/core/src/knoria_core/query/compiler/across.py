"""Figures kept in different tables, met on their breakdown (drill-across).

Revenue sits with purchases and spend with campaigns: each is computed over its own
table, grouped by the question's breakdown, and the groups are joined on it. A
breakdown reaches each table through the joins (a game, through game_id), or reads as
another column of the same values (a campaign's channel, a player's acquisition
channel: a shared axis the analysis measured). A ratio divides a figure of one table by
a figure of another. Where a breakdown or a filter reaches one table and not the other,
nothing is guessed: it says so.
"""

from sqlglot import exp

from knoria_core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from knoria_core.query.compiler.knowledge import (
    column_label,
    denominator,
    metric_by_id,
    metric_of,
    reaches,
    table_label,
    time_column,
)
from knoria_core.query.compiler.meet import meet, merged
from knoria_core.query.compiler.result import Compiled, CompileError
from knoria_core.query.compiler.single import OneTable, ratio
from knoria_core.query.notes import Note, note
from knoria_core.query.spec import Condition, Dimension, Measure, QuerySpec
from knoria_core.sqltree import Names, aliased, number
from knoria_core.sqltree import column as col


def _read_as(
    snapshot: KnowledgeSnapshot, part: str, table: str, column: str, notes: list[Note]
) -> tuple[str, str] | None:
    """Where the part's table finds (table, column): itself through its joins, or the
    other column of a shared axis it reaches."""
    if reaches(snapshot, part, table):
        return table, column
    # A key pointing at a parent is the parent's own axis (a purchase's game is the game):
    # a table reaching that parent reads it there.
    for join in snapshot.joins:
        pairs = dict(join.pairs)
        one_key = len(join.pairs) == 1 and column in pairs
        if join.child_table == table and one_key and reaches(snapshot, part, join.parent_table):
            return join.parent_table, pairs[column]
    # The likeliest reading first: the same column name, then the most values in common.
    found = [
        (axis, other)
        for axis in snapshot.shared_axes
        if (other := axis.side(table, column)) and reaches(snapshot, part, other[0])
    ]
    if not found:
        return None
    axis, other = max(found, key=lambda f: (f[1][1] == column, f[0].overlap, f[0].shared))
    notes.append(
        note(
            "across.axis",
            a=column_label(snapshot, table, column),
            b=column_label(snapshot, *other),
            n=axis.shared,
        )
    )
    return other


def _part_time(snapshot: KnowledgeSnapshot, part: str, measures: list[Measure]) -> str | None:
    metric: MetricKnowledge | None = next(
        (m for m in (metric_of(snapshot, x) for x in measures) if m), None
    )
    return time_column(snapshot.table(part), metric)


def across_query(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    tables: list[str],
    names: Names,
    *,
    whole: bool = True,
) -> tuple[exp.Select, Compiled]:
    """The query over the parts, and what it says (its sql left empty). `whole`: ranked
    and limited; otherwise left for a comparison around it to do."""
    if len({snapshot.table(t).source_id for t in tables}) > 1:
        raise CompileError("서로 다른 소스의 테이블은 한 질문에서 함께 계산하지 않습니다.")
    notes: list[Note] = []

    # Each measure goes to its table; a ratio across tables is split into its two sides.
    parts: dict[str, list[Measure]] = {table: [] for table in tables}

    def add(table: str, measure: Measure) -> tuple[str, int]:
        parts[table].append(measure)
        return table, len(parts[table]) - 1

    outputs: list[tuple[tuple[str, int], tuple[str, int] | None]] = []
    for measure in spec.measures:
        metric = metric_of(snapshot, measure)
        table = metric.table if metric else measure.table
        assert table is not None
        below_id = denominator(measure, metric)
        below = metric_by_id(snapshot, below_id) if below_id else None
        if below and below.table != table:
            numerator = measure.model_copy(update={"divide_by": None})
            outputs.append(
                (
                    add(table, numerator),
                    add(below.table, Measure(metric=below.id, label=below.label)),
                )
            )
        else:
            outputs.append((add(table, measure), None))

    built: dict[str, tuple[exp.Select, OneTable]] = {}
    for part, measures in parts.items():
        dimensions: list[Dimension] = []
        for dimension in spec.dimensions:
            if dimension.membership:
                dimensions.append(dimension)  # each part finds its own subject's rows
                continue
            found = _read_as(snapshot, part, dimension.table, dimension.column, notes)
            if found is None and dimension.time_grain:
                # A trend over time reads each table along its own time.
                time = _part_time(snapshot, part, measures)
                if time:
                    found = (part, time)
            if found is None:
                raise CompileError(
                    f"{table_label(snapshot, part)}의 수치를 {dimension.label}(으)로 나눌 방법이 "
                    "없습니다: 이어지는 조인도, 같은 값을 가진 컬럼도 없습니다."
                )
            dimensions.append(dimension.model_copy(update={"table": found[0], "column": found[1]}))
        filters: list[Condition] = []
        for c in spec.filters:
            found = _read_as(snapshot, part, c.table, c.column, notes)
            if found is None:
                raise CompileError(
                    f"{column_label(snapshot, c.table, c.column)} 조건을 "
                    f"{table_label(snapshot, part)}에 걸 방법이 없습니다."
                )
            filters.append(c.model_copy(update={"table": found[0], "column": found[1]}))
        # A period relative to each row (within 90 days of signup) bounds the rows of the
        # tables that hold its date; a cohort's size, counted elsewhere, stays whole.
        windows = [w for w in spec.windows if reaches(snapshot, part, w.column.table)]
        side = spec.model_copy(
            update={
                "measures": measures,
                "dimensions": dimensions,
                "filters": filters,
                "windows": windows,
            }
        )
        table = OneTable(snapshot, side, part, names, part=True)
        built[part] = (table.build(), table)
        notes.extend(n for n in table.notes if n not in notes)

    aliases = {part: names("p") for part in built}
    order = list(built)
    count = len(spec.dimensions)
    query = meet([(aliases[p], built[p][0]) for p in order], count)
    everyone = [aliases[p] for p in order]
    select: list[exp.Expression] = []
    code_columns: dict[str, str] = {}
    name_columns: dict[str, str] = {}
    for i in range(count):
        d = f"d{i}"
        select.append(aliased(merged(d, everyone, len(order)), d))
        named = [aliases[p] for p in order if d in built[p][1].name_columns]
        if named:
            select.append(aliased(merged(f"{d}_name", named, len(order)), f"{d}_name"))
            name_columns[d] = next(
                built[p][1].name_columns[d] for p in order if d in built[p][1].name_columns
            )
            continue
        coded = next(
            (built[p][1].code_columns[d] for p in order if d in built[p][1].code_columns), None
        )
        if coded:
            code_columns[d] = coded
    dimension_columns = len(select)
    for index, (value, below) in enumerate(outputs):
        above = col(aliases[value[0]], f"m{value[1]}")
        expression = ratio(above, col(aliases[below[0]], f"m{below[1]}")) if below else above
        select.append(aliased(expression, f"m{index}"))
    query = query.select(*select)
    time_at = [i for i, d in enumerate(spec.dimensions) if d.time_grain]
    if whole and time_at:
        position = 1 + sum(2 if f"d{i}" in name_columns else 1 for i in range(time_at[0]))
        query = query.order_by(exp.Ordered(this=number(position)))
    elif whole and spec.order != "none" and count:
        query = query.order_by(
            exp.Ordered(
                this=number(dimension_columns + 1), desc=spec.order == "desc", nulls_first=False
            )
        )
    if whole:
        query = query.limit(spec.limit)
    notes.insert(
        0,
        note(
            "across.met",
            tables=", ".join(table_label(snapshot, p) for p in order),
            breakdown=", ".join(d.label for d in spec.dimensions) or note("all"),
        ),
    )
    return query, Compiled(
        sql="",
        base_table=order[0],
        notes=notes,
        code_columns=code_columns,
        name_columns=name_columns,
    )
