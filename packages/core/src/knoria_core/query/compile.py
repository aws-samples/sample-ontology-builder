"""Compile a QuerySpec to one SQL statement, deterministically.

- The base table is the table of the measures; all measures share it.
- Dimensions and filters on other tables are reached through measured N:1 joins
  only (child -> parent), so a join never multiplies base rows. A join into one
  code group carries that group's condition.
- A period restricts the measure's time column, and the temporal partition key
  too, so the engine reads only the partitions in range. Without a period a
  snapshot table is read at its newest partition (a state, not a sum over days);
  an event table at its newest partition as well, and the answer says so.
"""

import re
from collections import deque
from dataclasses import dataclass, field
from datetime import date

import sqlglot

from knoria_core.analysis.profile import ident, literal
from knoria_core.knowledge.model import (
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from knoria_core.knowledge.sql import (
    column_type,
    condition_sql,
    exclusion_sql,
    inherited_exclusion_sql,
    inherited_exclusions,
    typed_literal,
)
from knoria_core.query.spec import Measure, QuerySpec

_AGG = {
    "sum": "sum({})",
    "avg": "avg({})",
    "min": "min({})",
    "max": "max({})",
    "count": "count({})",
    "count_distinct": "count(DISTINCT {})",
}


class CompileError(ValueError):
    """The spec cannot be compiled; the message says why, for the user."""


@dataclass
class Compiled:
    sql: str
    base_table: str
    notes: list[str] = field(default_factory=list)
    # Output column -> code domain id, so results can carry names next to codes.
    code_columns: dict[str, str] = field(default_factory=dict)
    # Output column -> name column selected beside it (as `<column>_name`).
    name_columns: dict[str, str] = field(default_factory=dict)


def _alias(index: int) -> str:
    return f"t{index}"


def _metric(snapshot: KnowledgeSnapshot, measure: Measure) -> MetricKnowledge | None:
    return None if measure.metric is None else _metric_by_id(snapshot, measure.metric)


def _metric_by_id(snapshot: KnowledgeSnapshot, metric_id: str) -> MetricKnowledge:
    for metric in snapshot.metrics:
        if metric.id == metric_id:
            if metric.status != "valid":
                raise CompileError(
                    f"지표 {metric.label}은(는) 검증되지 않았습니다: {metric.problems}"
                )
            return metric
    raise CompileError(f"없는 지표 {metric_id}")


def _denominator(measure: Measure, metric: MetricKnowledge | None) -> str | None:
    """The metric a measure is divided by: asked for in the question, or part of the metric
    itself (ARPPU is revenue over paying users)."""
    return measure.divide_by or (metric.divide_by if metric else None)


def measure_tables(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[str]:
    """The tables the measures are computed on, a ratio's denominator included, in order."""
    tables: list[str] = []
    for measure in spec.measures:
        metric = _metric(snapshot, measure)
        table = metric.table if metric else measure.table
        if not table:
            raise CompileError("지표도 테이블도 없는 측정값")
        tables.append(table)
        denominator = _denominator(measure, metric)
        if denominator:
            if metric is None:
                raise CompileError("비율은 등록된 지표끼리만 계산합니다.")
            tables.append(_metric_by_id(snapshot, denominator).table)
    return list(dict.fromkeys(tables))


def join_path(snapshot: KnowledgeSnapshot, start: str, goal: str) -> list[JoinKnowledge]:
    """Shortest chain of N:1 joins from `start` to `goal`."""
    if start == goal:
        return []
    outgoing: dict[str, list[JoinKnowledge]] = {}
    for join in snapshot.joins:
        outgoing.setdefault(join.child_table, []).append(join)
    queue: deque[tuple[str, list[JoinKnowledge]]] = deque([(start, [])])
    seen = {start}
    while queue:
        table, path = queue.popleft()
        for join in outgoing.get(table, []):
            if join.parent_table in seen:
                continue
            if join.parent_table == goal:
                return [*path, join]
            seen.add(join.parent_table)
            queue.append((join.parent_table, [*path, join]))
    raise CompileError(f"{start}에서 {goal}(으)로 이어지는 확인된 조인이 없습니다.")


def _time_column(table: TableKnowledge, metric: MetricKnowledge | None) -> str | None:
    if metric and metric.time_column:
        return metric.time_column
    times = [c.name for c in table.columns if c.role == "time"]
    return times[0] if times else (table.temporal_partition_keys or [None])[0]


def _partition_value(example: str, day: date) -> str:
    """Render a date the way the partition key writes it (2026-07-29, 20260729, 202607)."""
    if re.fullmatch(r"\d{8}", example):
        return day.strftime("%Y%m%d")
    if re.fullmatch(r"\d{6}", example):
        return day.strftime("%Y%m")
    if re.fullmatch(r"\d{4}-\d{2}", example):
        return day.strftime("%Y-%m")
    return day.isoformat()


def _period_sql(table: TableKnowledge, alias: str, column: str, start: date, end: date) -> str:
    kind = column_type(table, column).lower()
    ref = f"{alias}.{ident(column)}"
    if kind.startswith("date"):
        return f"{ref} BETWEEN DATE '{start}' AND DATE '{end}'"
    if kind.startswith("timestamp"):
        return (
            f"{ref} >= TIMESTAMP '{start} 00:00:00' "
            f"AND {ref} < TIMESTAMP '{end} 00:00:00' + INTERVAL '1' DAY"
        )
    # Text dates and times compare as text on their date prefix.
    example = table.latest_partition.get(column, "")
    if example and not re.match(r"\d{4}-\d{2}-\d{2}", example):
        low = literal(_partition_value(example, start))
        high = literal(_partition_value(example, end))
        return f"{ref} BETWEEN {low} AND {high}"
    return f"substr({ref}, 1, 10) BETWEEN '{start}' AND '{end}'"


def _as_day(table: TableKnowledge, column: str, ref: str) -> str:
    """A date or time column as a DATE, whatever it is written as."""
    kind = column_type(table, column).lower()
    if kind.startswith("date"):
        return ref
    if kind.startswith("timestamp"):
        return f"CAST({ref} AS DATE)"
    if re.fullmatch(r"\d{8}", table.latest_partition.get(column, "")):
        return f"CAST(date_parse({ref}, '%Y%m%d') AS DATE)"
    return f"date(substr(CAST({ref} AS VARCHAR), 1, 10))"


def _grain_sql(table: TableKnowledge, ref: str, column: str, grain: str) -> str:
    kind = column_type(table, column).lower()
    value = ref if kind.startswith(("date", "timestamp")) else f"date(substr({ref}, 1, 10))"
    return f"date_trunc('{grain}', {value})"


_NAME_SUFFIXES = ("kr_nm", "ko_nm", "_nm", "_name", "name")


def _labelled(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> str:
    found = next((c for c in snapshot.table(table_id).columns if c.name == column), None)
    return found.label if found and found.label else column


def _name_lookup(
    snapshot: KnowledgeSnapshot, table_id: str, column: str
) -> tuple[JoinKnowledge, str] | None:
    """(the join, the parent's name column) when `column` joins a reference table's key."""
    for join in snapshot.joins:
        if join.child_table != table_id or join.parent_conditions:
            continue
        keys = dict(join.pairs)
        if column not in keys:
            continue
        parent = snapshot.table(join.parent_table)
        if parent.role not in {"dictionary", "dimension"}:
            continue
        key = keys[column]
        # The name of what the key identifies shares its leading word:
        # col_04 -> col_06, not col_03.
        stem = key.split("_")[0]
        if len(join.pairs) > 1:
            # In a composite key (server_cd, game_id) only a column named for exactly
            # this key names it: server_nm for server_cd, nothing for game_id.
            exact = re.compile(rf"{re.escape(stem)}(_kr|_ko)?_(nm|name)")
            names = [c.name for c in parent.columns if exact.fullmatch(c.name)]
            if names:
                return join, sorted(names, key=lambda n: ("_kr_" not in n, n))[0]
            continue
        ranked = sorted(
            (
                (not candidate.name.startswith(stem), rank, candidate.name)
                for candidate in parent.columns
                if candidate.name != key
                for rank, suffix in enumerate(_NAME_SUFFIXES)
                if candidate.name.endswith(suffix)
            ),
        )
        if ranked:
            return join, ranked[0][2]
    return None


def _newest_day(table: TableKnowledge) -> date | None:
    """The newest day the table holds, when its partition key is a date."""
    for key in table.temporal_partition_keys:
        value = table.latest_partition.get(key, "")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value)
        if re.fullmatch(r"\d{8}", value):
            return date(int(value[:4]), int(value[4:6]), int(value[6:]))
    return None


def compile_spec(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> Compiled:
    if not spec.answerable or not spec.measures:
        raise CompileError(spec.reason or "무엇을 계산할지 정하지 못했습니다.")
    tables = measure_tables(snapshot, spec)
    if spec.compare:
        return _compared(snapshot, spec, tables)
    if len(tables) > 1:
        # Figures kept in different tables meet on their breakdown (drill-across).
        from knoria_core.query.across import compile_across

        return compile_across(snapshot, spec, tables)
    return compile_single(snapshot, spec, tables[0])


_COMPARE = {"=": "IS NOT DISTINCT FROM", "!=": "IS DISTINCT FROM"}


def _compared(snapshot: KnowledgeSnapshot, spec: QuerySpec, tables: list[str]) -> Compiled:
    """The groups whose figures compare as asked (a stored count against the rows
    counted): the query without its ranking, filtered on its measures, then ranked."""
    count = len(spec.measures)
    for c in spec.compare:
        if not 0 <= c.measure < count or (c.other is not None and not 0 <= c.other < count):
            raise CompileError("비교 조건이 없는 측정값을 가리킵니다.")
        if (c.other is None) == (c.value is None):
            raise CompileError("비교 조건에는 다른 측정값이나 숫자 하나가 필요합니다.")
    inner_spec = spec.model_copy(update={"compare": []})
    if len(tables) > 1:
        from knoria_core.query.across import compile_across

        inner = compile_across(snapshot, inner_spec, tables, whole=False)
    else:
        inner = compile_single(snapshot, inner_spec, tables[0], part=True)
    conditions = []
    for c in spec.compare:
        left = f"q.{ident(f'm{c.measure}')}"
        right = f"q.{ident(f'm{c.other}')}" if c.other is not None else repr(c.value)
        conditions.append(f"{left} {_COMPARE.get(c.op, c.op)} {right}")
    sql = f"SELECT * FROM ({inner.sql}) q WHERE {' AND '.join(conditions)}"
    shown = len(spec.dimensions) + len(inner.name_columns)
    time_at = [i for i, d in enumerate(spec.dimensions) if d.time_grain]
    if time_at:
        position = (
            1 + time_at[0] + sum(1 for i in range(time_at[0]) if f"d{i}" in inner.name_columns)
        )
        sql += f" ORDER BY {position} ASC"
    elif spec.order != "none" and spec.dimensions:
        sql += f" ORDER BY {shown + 1} {spec.order.upper()} NULLS LAST"
    sql += f" LIMIT {spec.limit}"
    try:
        sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError as error:
        raise CompileError(f"만든 SQL의 문법이 올바르지 않습니다: {error}") from error
    said = ", ".join(
        f"{spec.measures[c.measure].label} {c.op} "
        + (spec.measures[c.other].label if c.other is not None else f"{c.value:g}")
        for c in spec.compare
    )
    return Compiled(
        sql=sql,
        base_table=inner.base_table,
        notes=[*inner.notes, f"{said}인 경우만 남겼습니다."],
        code_columns=inner.code_columns,
        name_columns=inner.name_columns,
    )


def compile_single(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, base_id: str, *, part: bool = False
) -> Compiled:
    """Every measure over one table. `part`: one side of a drill-across, left unordered
    and unlimited, the whole query ranks and limits what they make together."""
    base = snapshot.table(base_id)
    notes: list[str] = []

    base_alias = _alias(0)
    # One alias per join, not per table: a user's first and last country are two joins
    # into the same country table.
    joined: dict[str, str] = {}
    joins_sql: list[str] = []

    def via(path: list[JoinKnowledge]) -> str:
        current = base_alias
        for join in path:
            if join.id in joined:
                current = joined[join.id]
                continue
            child, parent = current, _alias(len(joined) + 1)
            joined[join.id] = current = parent
            parent_table = snapshot.table(join.parent_table)
            on = [f"{child}.{ident(c)} = {parent}.{ident(p)}" for c, p in join.pairs]
            on += [
                f"{parent}.{ident(c)} = {typed_literal(column_type(parent_table, c), v)}"
                for c, v in join.parent_conditions
            ]
            if join.aligned_on:
                # Both daily: each child row meets its own day's parent row.
                day_child, day_parent = join.aligned_on
                on.append(
                    f"CAST({child}.{ident(day_child)} AS VARCHAR) = "
                    f"CAST({parent}.{ident(day_parent)} AS VARCHAR)"
                )
            else:
                on += [
                    f"{parent}.{ident(k)} = {typed_literal(column_type(parent_table, k), v)}"
                    for k, v in parent_table.latest_partition.items()
                ]
            joins_sql.append(
                f"LEFT JOIN {ident(parent_table.database)}.{ident(parent_table.name)} {parent} "
                f"ON {' AND '.join(on)}"
            )
        return current

    def column_of(table_id: str, column: str, path: list[JoinKnowledge] | None = None) -> str:
        table = snapshot.table(table_id)
        if not any(c.name == column for c in table.columns):
            raise CompileError(f"{table_id}에 없는 컬럼 {column}")
        if path is None:
            path = join_path(snapshot, base_id, table_id)
        return f"{via(path)}.{ident(column)}"

    select, group = [], []
    code_columns: dict[str, str] = {}
    name_columns: dict[str, str] = {}
    positions: list[int] = []  # SELECT position of each dimension (name columns interleave)
    for index, dimension in enumerate(spec.dimensions):
        ref = column_of(dimension.table, dimension.column)
        if dimension.time_grain:
            ref = _grain_sql(
                snapshot.table(dimension.table), ref, dimension.column, dimension.time_grain
            )
        name = f"d{index}"
        select.append(f"{ref} AS {ident(name)}")
        group.append(str(len(group) + 1))
        positions.append(len(group))
        column = next(
            c for c in snapshot.table(dimension.table).columns if c.name == dimension.column
        )
        if dimension.time_grain:
            continue
        if column.code_domain:
            code_columns[name] = column.code_domain
            continue
        # A code that joins a reference table shows that table's name next to it.
        named = _name_lookup(snapshot, dimension.table, dimension.column)
        if named:
            join, name_column = named
            path = [*join_path(snapshot, base_id, join.child_table), join]
            ref = column_of(join.parent_table, name_column, path)
            select.append(f"{ref} AS {ident(name + '_name')}")
            group.append(str(len(group) + 1))
            name_columns[name] = name_column

    where: list[str] = []
    metric_time: str | None = None

    def denominator_of(measure: Measure, metric: MetricKnowledge | None) -> str | None:
        # A side of a drill-across leaves a denominator of another table to the whole.
        found = _denominator(measure, metric)
        if found and part and _metric_by_id(snapshot, found).table != base_id:
            return None
        return found

    single = len(spec.measures) == 1 and not denominator_of(
        spec.measures[0], _metric(snapshot, spec.measures[0])
    )

    def metric_expression(metric: MetricKnowledge) -> str:
        nonlocal metric_time
        target = column_of(base_id, metric.target_column) if metric.target_column else "*"
        conditions = [
            condition_sql(base, f.column, f.op, f.value, ref=column_of(base_id, f.column))
            for f in metric.filters
        ]
        metric_time = metric_time or metric.time_column
        notes.extend(f"{metric.label}: {u}" for u in metric.unknowns)
        if single or not conditions:
            where.extend(conditions)
            return _AGG[metric.aggregation].format(target)
        # Beside other metrics, a metric keeps its filters to itself.
        value = target if target != "*" else "1"
        return _AGG[metric.aggregation].format(
            f"CASE WHEN {' AND '.join(conditions)} THEN {value} END"
        )

    for index, measure in enumerate(spec.measures):
        metric = _metric(snapshot, measure)
        if metric:
            expression = metric_expression(metric)
            denominator_id = denominator_of(measure, metric)
            if denominator_id:
                denominator = metric_expression(_metric_by_id(snapshot, denominator_id))
                expression = f"CAST({expression} AS DOUBLE) / nullif({denominator}, 0)"
        else:
            if measure.aggregation is None:
                raise CompileError("임시 집계에는 집계 방법이 필요합니다.")
            target = column_of(base_id, measure.column) if measure.column else "*"
            expression = _AGG[measure.aggregation].format(target)
        select.append(f"{expression} AS {ident(f'm{index}')}")

    # A table-wide rule, not a choice per question: every figure leaves these rows out.
    where += exclusion_sql(base, base_alias)
    notes += [
        f"{c.label or c.name} = {c.excludes_rows_when}인 행은 집계에서 뺐습니다."
        for c in base.columns
        if c.excludes_rows_when is not None
    ]
    where += inherited_exclusion_sql(snapshot, base, base_alias)
    for join in inherited_exclusions(snapshot, base):
        parent = snapshot.table(join.parent_table)
        rule = ", ".join(
            f"{c.label or c.name} = {c.excludes_rows_when}"
            for c in parent.columns
            if c.excludes_rows_when is not None
        )
        notes.append(f"{parent.label or parent.name}에서 {rule}인 대상의 행은 집계에서 뺐습니다.")

    for condition in spec.filters:
        table = snapshot.table(condition.table)
        ref = column_of(condition.table, condition.column)
        where.append(condition_sql(table, condition.column, condition.op, condition.value, ref=ref))

    for window in spec.windows:
        # Each row's own period: its date from its anchor's date (a purchase from signup).
        own, anchor = window.column, window.anchor
        day = _as_day(snapshot.table(own.table), own.column, column_of(own.table, own.column))
        start = _as_day(
            snapshot.table(anchor.table), anchor.column, column_of(anchor.table, anchor.column)
        )
        where.append(
            f"{day} >= date_add('day', {window.start_days}, {start}) "
            f"AND {day} < date_add('day', {window.end_days}, {start})"
        )
        notes.append(
            f"{_labelled(snapshot, own.table, own.column)}이(가) "
            f"{_labelled(snapshot, anchor.table, anchor.column)}부터 "
            f"{window.start_days}일 이상 {window.end_days}일 미만인 행만 셌습니다. "
            f"그 기간이 아직 다 지나지 않은 대상은 지난 만큼만 들어갑니다."
        )

    time_column = metric_time or _time_column(base, None)
    alias = base_alias
    if spec.period:
        if time_column:
            where.append(_period_sql(base, alias, time_column, spec.period.start, spec.period.end))
        for key in base.temporal_partition_keys:
            if key != time_column:
                example = base.latest_partition.get(key, "")
                where.append(
                    f"{alias}.{ident(key)} BETWEEN "
                    f"{literal(_partition_value(example, spec.period.start))} AND "
                    f"{literal(_partition_value(example, spec.period.end))}"
                )
        if base.role == "snapshot":
            notes.append("스냅샷 테이블을 기간으로 읽어 기준일마다 중복될 수 있습니다.")
        newest = _newest_day(base)
        if newest and spec.period.start > newest:
            notes.append(
                f"요청 기간({spec.period.start}~{spec.period.end})에는 데이터가 없습니다. "
                f"최신 데이터는 {newest}까지입니다."
            )
    elif base.latest_partition and any(
        d.time_grain and d.table == base_id for d in spec.dimensions
    ):
        # A trend without a period is a trend over everything there is.
        notes.append("기간을 지정하지 않아 전체 기간을 읽었습니다.")
    elif base.latest_partition:
        where += [
            f"{alias}.{ident(k)} = {typed_literal(column_type(base, k), v)}"
            for k, v in base.latest_partition.items()
        ]
        latest = ", ".join(f"{k}={v}" for k, v in base.latest_partition.items())
        notes.append(f"기간을 지정하지 않아 최신 데이터({latest}) 기준입니다.")

    sql = f"SELECT {', '.join(select)} FROM {ident(base.database)}.{ident(base.name)} {alias}"
    if joins_sql:
        sql += " " + " ".join(joins_sql)
    if where:
        sql += " WHERE " + " AND ".join(where)
    if group:
        sql += " GROUP BY " + ", ".join(group)
    time_positions = [positions[i] for i, d in enumerate(spec.dimensions) if d.time_grain]
    if part:
        pass
    elif time_positions:
        # A time series always reads in time order.
        sql += f" ORDER BY {time_positions[0]} ASC"
    elif spec.order != "none" and spec.dimensions:
        # Rank by the first measure, which follows every dimension and name column.
        sql += f" ORDER BY {len(group) + 1} {spec.order.upper()}"
    if not part:
        sql += f" LIMIT {spec.limit}"
    try:
        sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError as error:
        raise CompileError(f"만든 SQL의 문법이 올바르지 않습니다: {error}") from error
    return Compiled(
        sql=sql,
        base_table=base_id,
        notes=notes,
        code_columns=code_columns,
        name_columns=name_columns,
    )
