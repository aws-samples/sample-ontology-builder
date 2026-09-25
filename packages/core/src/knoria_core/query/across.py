"""Figures kept in different tables, met on their breakdown (drill-across).

Revenue sits with purchases and spend with campaigns: each is computed over its own
table, grouped by the question's breakdown, and the groups are joined on it. A
breakdown reaches each table through the joins (a game, through game_id), or reads as
another column of the same values (a campaign's channel, a player's acquisition
channel: a shared axis the analysis measured). A ratio divides a figure of one table by
a figure of another. Where a breakdown or a filter reaches one table and not the other,
nothing is guessed: it says so.
"""

from sqlglot import errors as sqlglot_errors
from sqlglot import parse_one

from knoria_core.analysis.profile import ident, literal
from knoria_core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from knoria_core.query.compile import (
    Compiled,
    CompileError,
    _denominator,
    _metric,
    _metric_by_id,
    _time_column,
    compile_single,
    join_path,
)
from knoria_core.query.spec import Condition, Dimension, Measure, QuerySpec

# Stands for a missing value when joining the groups of two tables: NULL meets NULL.
_MISSING = literal("∅")


def _reaches(snapshot: KnowledgeSnapshot, start: str, table: str) -> bool:
    try:
        join_path(snapshot, start, table)
    except CompileError:
        return False
    return True


# A label longer than this is a description written as a label: the table's name reads better.
_SHORT_LABEL = 24


def _label(snapshot: KnowledgeSnapshot, table_id: str) -> str:
    table = snapshot.table(table_id)
    short = table.label and len(table.label) <= _SHORT_LABEL
    return table.label if short else table.name


def _column_label(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> str:
    table = snapshot.table(table_id)
    found = next((c for c in table.columns if c.name == column), None)
    return f"{_label(snapshot, table_id)}.{(found.label if found and found.label else column)}"


def _read_as(
    snapshot: KnowledgeSnapshot, part: str, table: str, column: str, notes: list[str]
) -> tuple[str, str] | None:
    """Where the part's table finds (table, column): itself through its joins, or the
    other column of a shared axis it reaches."""
    if _reaches(snapshot, part, table):
        return table, column
    # A key pointing at a parent is the parent's own axis (a purchase's game is the game):
    # a table reaching that parent reads it there.
    for join in snapshot.joins:
        pairs = dict(join.pairs)
        one_key = len(join.pairs) == 1 and column in pairs
        if join.child_table == table and one_key and _reaches(snapshot, part, join.parent_table):
            return join.parent_table, pairs[column]
    # The likeliest reading first: the same column name, then the most values in common.
    found = [
        (axis, other)
        for axis in snapshot.shared_axes
        if (other := axis.side(table, column)) and _reaches(snapshot, part, other[0])
    ]
    if not found:
        return None
    axis, other = max(found, key=lambda f: (f[1][1] == column, f[0].overlap, f[0].shared))
    notes.append(
        f"{_column_label(snapshot, table, column)}와(과) "
        f"{_column_label(snapshot, *other)}을(를) 같은 기준으로 맞췄습니다"
        f"(값 {axis.shared}개가 같음)."
    )
    return other


def _part_time(snapshot: KnowledgeSnapshot, part: str, measures: list[Measure]) -> str | None:
    metric: MetricKnowledge | None = next(
        (m for m in (_metric(snapshot, x) for x in measures) if m), None
    )
    return _time_column(snapshot.table(part), metric)


def compile_across(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, tables: list[str], *, whole: bool = True
) -> Compiled:
    """`whole`: ranked and limited; otherwise left for a comparison around it to do."""
    if len({snapshot.table(t).source_id for t in tables}) > 1:
        raise CompileError("서로 다른 소스의 테이블은 한 질문에서 함께 계산하지 않습니다.")
    notes: list[str] = []

    # Each measure goes to its table; a ratio across tables is split into its two sides.
    parts: dict[str, list[Measure]] = {table: [] for table in tables}

    def add(table: str, measure: Measure) -> tuple[str, int]:
        parts[table].append(measure)
        return table, len(parts[table]) - 1

    outputs: list[tuple[tuple[str, int], tuple[str, int] | None]] = []
    for measure in spec.measures:
        metric = _metric(snapshot, measure)
        table = metric.table if metric else measure.table
        assert table is not None
        denominator_id = _denominator(measure, metric)
        denominator = _metric_by_id(snapshot, denominator_id) if denominator_id else None
        if denominator and denominator.table != table:
            numerator = measure.model_copy(update={"divide_by": None})
            outputs.append(
                (
                    add(table, numerator),
                    add(
                        denominator.table,
                        Measure(metric=denominator.id, label=denominator.label),
                    ),
                )
            )
        else:
            outputs.append((add(table, measure), None))

    compiled: dict[str, Compiled] = {}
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
                    f"{_label(snapshot, part)}의 수치를 {dimension.label}(으)로 나눌 방법이 "
                    "없습니다: 이어지는 조인도, 같은 값을 가진 컬럼도 없습니다."
                )
            dimensions.append(dimension.model_copy(update={"table": found[0], "column": found[1]}))
        filters: list[Condition] = []
        for condition in spec.filters:
            found = _read_as(snapshot, part, condition.table, condition.column, notes)
            if found is None:
                raise CompileError(
                    f"{_column_label(snapshot, condition.table, condition.column)} 조건을 "
                    f"{_label(snapshot, part)}에 걸 방법이 없습니다."
                )
            filters.append(condition.model_copy(update={"table": found[0], "column": found[1]}))
        # A period relative to each row (within 90 days of signup) bounds the rows of the
        # tables that hold its date; a cohort's size, counted elsewhere, stays whole.
        windows = [w for w in spec.windows if _reaches(snapshot, part, w.column.table)]
        side = spec.model_copy(
            update={
                "measures": measures,
                "dimensions": dimensions,
                "filters": filters,
                "windows": windows,
            }
        )
        compiled[part] = compile_single(snapshot, side, part, part=True)
        notes.extend(n for n in compiled[part].notes if n not in notes)

    names = {part: f"p{i}" for i, part in enumerate(compiled)}
    order = list(compiled)
    count = len(spec.dimensions)

    def key(alias: str, i: int) -> str:
        return f"coalesce(CAST({alias}.{ident(f'd{i}')} AS VARCHAR), {_MISSING})"

    def merged(i: int, before: list[str], column: str) -> str:
        values = ", ".join(f"CAST({a}.{ident(column)} AS VARCHAR)" for a in before)
        return f"coalesce({values})" if len(before) > 1 else values

    source = names[order[0]]
    for k, part in enumerate(order[1:], start=1):
        before = [names[p] for p in order[:k]]
        alias = names[part]
        if count:
            on = " AND ".join(
                f"coalesce({merged(i, before, f'd{i}')}, {_MISSING}) = {key(alias, i)}"
                for i in range(count)
            )
            source += f" FULL OUTER JOIN {alias} ON {on}"
        else:
            source += f" CROSS JOIN {alias}"

    everyone = [names[p] for p in order]
    select: list[str] = []
    code_columns: dict[str, str] = {}
    name_columns: dict[str, str] = {}
    for i in range(count):
        d = f"d{i}"
        select.append(f"{merged(i, everyone, d)} AS {ident(d)}")
        named = [names[p] for p in order if d in compiled[p].name_columns]
        if named:
            select.append(f"{merged(i, named, d + '_name')} AS {ident(d + '_name')}")
            name_columns[d] = next(
                compiled[p].name_columns[d] for p in order if d in compiled[p].name_columns
            )
            continue
        coded = next(
            (compiled[p].code_columns[d] for p in order if d in compiled[p].code_columns), None
        )
        if coded:
            code_columns[d] = coded
    dimension_columns = len(select)
    for index, (value, denominator) in enumerate(outputs):
        numerator = f"{names[value[0]]}.{ident(f'm{value[1]}')}"
        if denominator:
            below = f"{names[denominator[0]]}.{ident(f'm{denominator[1]}')}"
            expression = f"CAST({numerator} AS DOUBLE) / nullif({below}, 0)"
        else:
            expression = numerator
        select.append(f"{expression} AS {ident(f'm{index}')}")

    ctes = ", ".join(f"{names[p]} AS ({compiled[p].sql})" for p in order)
    sql = f"WITH {ctes} SELECT {', '.join(select)} FROM {source}"
    time_at = [i for i, d in enumerate(spec.dimensions) if d.time_grain]
    if not whole:
        pass
    elif time_at:
        position = 1 + sum(2 if f"d{i}" in name_columns else 1 for i in range(time_at[0]))
        sql += f" ORDER BY {position} ASC"
    elif spec.order != "none" and count:
        sql += f" ORDER BY {dimension_columns + 1} {spec.order.upper()} NULLS LAST"
    if whole:
        sql += f" LIMIT {spec.limit}"
    try:
        parse_one(sql, dialect="trino")
    except sqlglot_errors.ParseError as error:
        raise CompileError(f"만든 SQL의 문법이 올바르지 않습니다: {error}") from error
    breakdown = ", ".join(d.label for d in spec.dimensions) or "전체"
    notes.insert(
        0,
        f"{', '.join(_label(snapshot, p) for p in order)}의 수치를 각각 집계해 "
        f"{breakdown} 기준으로 맞췄습니다. 한쪽에만 있는 값은 빈칸입니다.",
    )
    return Compiled(
        sql=sql,
        base_table=order[0],
        notes=notes,
        code_columns=code_columns,
        name_columns=name_columns,
    )
