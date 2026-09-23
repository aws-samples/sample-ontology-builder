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
from knoria_core.knowledge.sql import column_type, condition_sql, typed_literal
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
    if measure.metric is None:
        return None
    for metric in snapshot.metrics:
        if metric.id == measure.metric:
            if metric.status != "valid":
                raise CompileError(
                    f"지표 {metric.label}은(는) 검증되지 않았습니다: {metric.problems}"
                )
            return metric
    raise CompileError(f"없는 지표 {measure.metric}")


def _base_table(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> str:
    tables = set()
    for measure in spec.measures:
        metric = _metric(snapshot, measure)
        table = metric.table if metric else measure.table
        if not table:
            raise CompileError("지표도 테이블도 없는 측정값")
        tables.add(table)
    if len(tables) != 1:
        raise CompileError(
            "서로 다른 테이블의 측정값을 한 번에 계산하는 것은 아직 지원하지 않습니다."
        )
    return tables.pop()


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


def _grain_sql(table: TableKnowledge, ref: str, column: str, grain: str) -> str:
    kind = column_type(table, column).lower()
    value = ref if kind.startswith(("date", "timestamp")) else f"date(substr({ref}, 1, 10))"
    return f"date_trunc('{grain}', {value})"


_NAME_SUFFIXES = ("kr_nm", "ko_nm", "_nm", "_name", "name")


def _name_lookup(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> tuple[str, str] | None:
    """(reference table, its name column) when `column` joins a reference table's key."""
    for join in snapshot.joins:
        if join.child_table != table_id or join.parent_conditions:
            continue
        if [c for c, _ in join.pairs] != [column]:
            continue
        parent = snapshot.table(join.parent_table)
        if parent.role not in {"dictionary", "dimension"}:
            continue
        key = join.pairs[0][1]
        # The name of what the key identifies shares its leading word:
        # col_04 -> col_06, not col_03.
        stem = key.split("_")[0]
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
            return parent.id, ranked[0][2]
    return None


def compile_spec(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> Compiled:
    if not spec.answerable or not spec.measures:
        raise CompileError(spec.reason or "무엇을 계산할지 정하지 못했습니다.")
    base_id = _base_table(snapshot, spec)
    base = snapshot.table(base_id)
    notes: list[str] = []

    aliases = {base_id: _alias(0)}
    joins_sql: list[str] = []

    def reach(table_id: str) -> str:
        if table_id in aliases:
            return aliases[table_id]
        for join in join_path(snapshot, base_id, table_id):
            if join.parent_table in aliases:
                continue
            child = aliases[join.child_table]
            parent = _alias(len(aliases))
            aliases[join.parent_table] = parent
            parent_table = snapshot.table(join.parent_table)
            on = [f"{child}.{ident(c)} = {parent}.{ident(p)}" for c, p in join.pairs]
            on += [
                f"{parent}.{ident(c)} = {typed_literal(column_type(parent_table, c), v)}"
                for c, v in join.parent_conditions
            ]
            on += [
                f"{parent}.{ident(k)} = {typed_literal(column_type(parent_table, k), v)}"
                for k, v in parent_table.latest_partition.items()
            ]
            joins_sql.append(
                f"LEFT JOIN {ident(parent_table.database)}.{ident(parent_table.name)} {parent} "
                f"ON {' AND '.join(on)}"
            )
        return aliases[table_id]

    def column_of(table_id: str, column: str) -> str:
        table = snapshot.table(table_id)
        if not any(c.name == column for c in table.columns):
            raise CompileError(f"{table_id}에 없는 컬럼 {column}")
        return f"{reach(table_id)}.{ident(column)}"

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
            parent_table, name_column = named
            select.append(f"{column_of(parent_table, name_column)} AS {ident(name + '_name')}")
            group.append(str(len(group) + 1))
            name_columns[name] = name_column

    where: list[str] = []
    metric_time: str | None = None
    single = len(spec.measures) == 1
    for index, measure in enumerate(spec.measures):
        metric = _metric(snapshot, measure)
        if metric:
            target = column_of(base_id, metric.target_column) if metric.target_column else "*"
            conditions = [
                condition_sql(base, f.column, f.op, f.value, ref=column_of(base_id, f.column))
                for f in metric.filters
            ]
            if single or not conditions:
                where += conditions
                expression = _AGG[metric.aggregation].format(target)
            else:
                # Beside other measures, a metric keeps its filters to itself.
                value = target if target != "*" else "1"
                expression = _AGG[metric.aggregation].format(
                    f"CASE WHEN {' AND '.join(conditions)} THEN {value} END"
                )
            metric_time = metric_time or metric.time_column
            notes += [f"{metric.label}: {u}" for u in metric.unknowns]
        else:
            if measure.aggregation is None:
                raise CompileError("임시 집계에는 집계 방법이 필요합니다.")
            target = column_of(base_id, measure.column) if measure.column else "*"
            expression = _AGG[measure.aggregation].format(target)
        select.append(f"{expression} AS {ident(f'm{index}')}")

    for condition in spec.filters:
        table = snapshot.table(condition.table)
        ref = column_of(condition.table, condition.column)
        where.append(condition_sql(table, condition.column, condition.op, condition.value, ref=ref))

    time_column = metric_time or _time_column(base, None)
    alias = aliases[base_id]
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
    if time_positions:
        # A time series always reads in time order.
        sql += f" ORDER BY {time_positions[0]} ASC"
    elif spec.order != "none" and spec.dimensions:
        # Rank by the first measure, which follows every dimension and name column.
        sql += f" ORDER BY {len(group) + 1} {spec.order.upper()}"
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
