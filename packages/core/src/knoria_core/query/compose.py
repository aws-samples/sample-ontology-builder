"""A query over another: the inner one computed first (each player's total), its rows
aggregated again by the outer one (the median of those totals by country, how many
players fall in each range of them).

The inner query compiles as any question does, the knowledge's joins, periods and
rules and all; the outer one reads only its columns: d0, d1… for its dimensions and
m0, m1… for its measures.
"""

import re

import sqlglot

from knoria_core.analysis.profile import ident
from knoria_core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from knoria_core.knowledge.sql import LiteralError, condition_sql
from knoria_core.query.compile import (
    _AGG,
    Compiled,
    CompileError,
    _bins_sql,
    compile_single,
    measure_tables,
)
from knoria_core.query.spec import QuerySpec

_OUTPUT = re.compile(r"^(d|m)(\d+)$")


def compile_over(snapshot: KnowledgeSnapshot, spec: QuerySpec, *, part: bool = False) -> Compiled:
    """`part`: figures derived from these after (a share, a difference) rank and limit
    the whole; left unordered and unlimited here."""
    over = spec.over
    assert over is not None
    if any(m.derive for m in over.measures):
        raise CompileError("안쪽 질의에는 파생 값 없이 집계만 둡니다.")
    if not over.measures:
        raise CompileError("안쪽 질의에 집계할 측정값이 없습니다.")
    unsupported = [
        name
        for name, used in (
            (
                "행 단위 계산",
                any(m.derive or m.period_shift or m.window or m.between for m in spec.measures),
            ),
            (
                "다른 테이블 유무",
                bool(spec.memberships) or any(d.membership for d in spec.dimensions),
            ),
            ("상대 기간", bool(spec.windows)),
        )
        if used
    ]
    if unsupported:
        raise CompileError(f"안쪽 질의 위의 {', '.join(unsupported)}은(는) 아직 지원하지 않습니다.")
    inner_spec = QuerySpec(
        answerable=True,
        measures=over.measures,
        dimensions=over.dimensions,
        filters=over.filters,
        period=over.period,
        windows=over.windows,
        memberships=over.memberships,
        order="none",
    )
    tables = measure_tables(snapshot, inner_spec)
    if len(tables) > 1:
        from knoria_core.query.across import compile_across

        inner = compile_across(snapshot, inner_spec, tables, whole=False)
    else:
        inner = compile_single(snapshot, inner_spec, tables[0], part=True)

    def output(column: str, what: str) -> tuple[str, int]:
        found = _OUTPUT.match(column or "")
        limit = len(over.dimensions) if found and found[1] == "d" else len(over.measures)
        if not found or int(found[2]) >= limit:
            raise CompileError(
                f"{what}: 안쪽 결과에 없는 컬럼 {column!r}입니다 (d0…, m0…만 씁니다)."
            )
        return found[1], int(found[2])

    # The inner rows as a table, for typed conditions on them.
    def kind(column: str) -> str:
        prefix, index = output(column, column)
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

    select: list[str] = []
    group: list[str] = []
    name_columns: dict[str, str] = {}
    code_columns: dict[str, str] = {}
    order = ""
    for index, dimension in enumerate(spec.dimensions):
        prefix, source = output(dimension.column, dimension.label)
        ref = f"q.{ident(dimension.column)}"
        if dimension.bins:
            order = order or f"min({ref})"
            ref = _bins_sql(ref, dimension.bins)
        if dimension.time_grain:
            # An inner figure that is a day (each subject's first day), by day, week, month.
            day = f"try(date(substr(CAST({ref} AS VARCHAR), 1, 10)))"
            ref = f"date_trunc('{dimension.time_grain}', {day})"
        select.append(f"{ref} AS {ident(f'd{index}')}")
        group.append(str(len(select)))
        if dimension.time_grain and not order:
            order = f"{len(select)} ASC"
        if prefix == "m" or dimension.bins or dimension.time_grain:
            continue
        inner_name = f"d{source}"
        if inner_name in inner.name_columns:
            select.append(f"q.{ident(inner_name + '_name')} AS {ident(f'd{index}_name')}")
            group.append(str(len(select)))
            name_columns[f"d{index}"] = inner.name_columns[inner_name]
        elif inner_name in inner.code_columns:
            code_columns[f"d{index}"] = inner.code_columns[inner_name]
        if over.dimensions[source].time_grain and not order:
            order = f"{len(select) - (1 if inner_name in inner.name_columns else 0)} ASC"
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
    for index, measure in enumerate(spec.measures):
        if measure.metric or measure.aggregation is None:
            raise CompileError(
                f"{measure.label}: 안쪽 결과를 다시 집계할 방법(aggregation)이 필요합니다."
            )
        target = "*"
        if measure.column:
            output(measure.column, measure.label)
            target = f"q.{ident(measure.column)}"
        if measure.filters:
            # Only the rows this measure keeps (those above a line: the numerator of a share).
            kept = []
            for condition in measure.filters:
                output(condition.column, measure.label)
                try:
                    kept.append(
                        condition_sql(
                            rows,
                            condition.column,
                            condition.op,
                            condition.value,
                            ref=f"q.{ident(condition.column)}",
                        )
                    )
                except LiteralError as error:
                    raise CompileError(f"조건 값이 컬럼에 맞지 않습니다: {error}") from error
            value = target if target != "*" else "1"
            target = f"CASE WHEN {' AND '.join(kept)} THEN {value} END"
        if measure.aggregation in {"first", "last"}:
            if not measure.column or not measure.by:
                raise CompileError(f"{measure.label}: first·last에는 column과 by가 필요합니다.")
            output(measure.by, measure.label)
            picked = "min_by" if measure.aggregation == "first" else "max_by"
            value = f"{picked}({target}, q.{ident(measure.by)})"
        else:
            value = _AGG[measure.aggregation].format(target)
        select.append(f"{value} AS {ident(f'm{index}')}")

    where = []
    for condition in spec.filters:
        output(condition.column, condition.column)
        try:
            where.append(
                condition_sql(
                    rows,
                    condition.column,
                    condition.op,
                    condition.value,
                    ref=f"q.{ident(condition.column)}",
                )
            )
        except LiteralError as error:
            raise CompileError(f"조건 값이 컬럼에 맞지 않습니다: {error}") from error

    sql = f"SELECT {', '.join(select)} FROM ({inner.sql}) q"
    if where:
        sql += f" WHERE {' AND '.join(where)}"
    if group:
        sql += f" GROUP BY {', '.join(group)}"
    if part:
        pass
    elif order:
        sql += f" ORDER BY {order}"
    elif spec.order != "none" and spec.dimensions:
        sql += f" ORDER BY {len(select) - len(spec.measures) + 1} {spec.order.upper()} NULLS LAST"
    if spec.offset and not part:
        sql += f" OFFSET {spec.offset}"
    if not part:
        sql += f" LIMIT {spec.limit}"
    try:
        sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError as error:
        raise CompileError(f"만든 SQL의 문법이 올바르지 않습니다: {error}") from error
    said = ", ".join(m.label for m in over.measures)
    by = ", ".join(d.label for d in over.dimensions) or "전체"
    return Compiled(
        sql=sql,
        base_table=inner.base_table,
        notes=[f"먼저 {by}마다 {said}을(를) 구한 뒤, 그 값을 다시 집계했습니다.", *inner.notes],
        code_columns=code_columns,
        name_columns=name_columns,
    )
