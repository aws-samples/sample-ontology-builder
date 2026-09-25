"""After aggregating: figures made from the aggregated ones, and what is kept of them.

The measures a question aggregates (on one table or several) are computed first, over
the question's period and, for a measure moved in time, over the period before it or a
year before; the groups meet on the breakdown. Over them come the derived figures
(a difference, a share of the total, a running total, a moving average, the previous
row, a change rate), then the groups compared as asked and the first n within each
group, then the ranking and the rows kept.
"""

from datetime import date, timedelta

import sqlglot

from knoria_core.analysis.profile import ident, literal
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.compile import (
    Compiled,
    CompileError,
    compile_single,
    measure_tables,
)
from knoria_core.query.spec import Period, QuerySpec

_MISSING = literal("∅")
_COMPARE = {"=": "IS NOT DISTINCT FROM", "!=": "IS DISTINCT FROM"}
# Derived figures read along time: they need a dimension grained by day, week, month.
_ALONG_TIME = {"running_total", "moving_average", "previous"}


def needs_post(spec: QuerySpec) -> bool:
    return bool(
        spec.compare
        or spec.top_per_group
        or spec.offset
        or any(m.derive or m.period_shift for m in spec.measures)
        or any(d.fill for d in spec.dimensions)
    )


def _month_end(day: date) -> date:
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def _months_later(day: date, months: int) -> date:
    """The same day `months` later (earlier when negative), kept within its month; a
    month's last day stays the last."""
    index = day.year * 12 + day.month - 1 + months
    first = date(index // 12, index % 12 + 1, 1)
    last = _month_end(first)
    return last if day == _month_end(day) else first.replace(day=min(day.day, last.day))


def _shifted(period: Period, shift: str) -> Period:
    """The period before the question's: a year before; for a period from a month's
    first day, the same days of the months before it (a month so far against the same
    days of the last, a whole month against the whole last); otherwise as many days just
    before."""
    start, end = period.start, period.end
    if shift == "year_ago":
        return Period(start=_months_later(start, -12), end=_months_later(end, -12))
    if start.day == 1:
        months = (end.year - start.year) * 12 + end.month - start.month + 1
        return Period(start=_months_later(start, -months), end=_months_later(end, -months))
    return Period(start=start - (end - start) - timedelta(days=1), end=start - timedelta(days=1))


_STEPS = {
    "day": "INTERVAL '1' DAY",
    "week": "INTERVAL '7' DAY",
    "month": "INTERVAL '1' MONTH",
    "year": "INTERVAL '1' YEAR",
}


def _calendar(grain: str, period: Period | None, rows: str) -> str:
    """Every period of the grain from the question's start to its end, or from the rows'
    first to their last: one row `d` (a DATE) each."""
    step = _STEPS[grain]
    if period:
        low = f"CAST(date_trunc('{grain}', DATE '{period.start}') AS DATE)"
        high = f"CAST(date_trunc('{grain}', DATE '{period.end}') AS DATE)"
        return f"SELECT u.d FROM UNNEST(sequence({low}, {high}, {step})) AS u(d)"
    return (
        "SELECT u.d FROM (SELECT min(CAST(r0.d0 AS DATE)) AS low, max(CAST(r0.d0 AS DATE)) AS high "
        f"FROM ({rows}) r0) b CROSS JOIN UNNEST(sequence(b.low, b.high, {step})) AS u(d)"
    )


def _inner(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> Compiled:
    if spec.over is not None:
        # Over a query computed first: its rows aggregated again, then derived from.
        from knoria_core.query.compose import compile_over

        return compile_over(snapshot, spec, part=True)
    tables = measure_tables(snapshot, spec)
    if len(tables) > 1:
        from knoria_core.query.across import compile_across

        return compile_across(snapshot, spec, tables, whole=False)
    return compile_single(snapshot, spec, tables[0], part=True)


def compile_post(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> Compiled:
    measures = spec.measures
    base = [i for i, m in enumerate(measures) if m.derive is None]
    if not base:
        raise CompileError("파생 값은 집계한 측정값에서 만듭니다: 집계할 측정값이 없습니다.")
    for m in measures:
        d = m.derive
        if d is None:
            continue
        for ref in (d.of, d.other):
            if ref is not None and (not 0 <= ref < len(measures) or measures[ref].derive):
                raise CompileError(f"{m.label}: 파생 값은 집계한 측정값에서만 만듭니다.")
        if d.op in {"difference", "sum", "ratio"} and d.other is None:
            raise CompileError(f"{m.label}: 두 측정값이 필요합니다.")
    time_at = next((i for i, d in enumerate(spec.dimensions) if d.time_grain), None)
    along = [
        m
        for m in measures
        if m.derive
        and (
            m.derive.op in _ALONG_TIME or (m.derive.op == "change_rate" and m.derive.other is None)
        )
    ]
    if along and time_at is None:
        raise CompileError(
            f"{along[0].label}: 누적·이동 평균·직전 값은 일·주·월 같은 시간 기준이 있어야 합니다."
        )
    shifts = sorted({measures[i].period_shift for i in base if measures[i].period_shift})
    if shifts and spec.over is not None:
        raise CompileError("안쪽 질의 위에서는 기간을 옮겨 비교하는 것을 아직 지원하지 않습니다.")
    if shifts and spec.period is None:
        raise CompileError("이전 기간과 비교하려면 질문의 기간이 필요합니다.")
    if shifts and time_at is not None:
        raise CompileError(
            "시간 기준으로 나눈 추이에서는 기간을 옮기지 않고 직전 값(previous)으로 비교합니다."
        )

    notes: list[str] = []
    # One aggregation per period: the question's, and each shifted one.
    parts: list[tuple[str | None, list[int], Compiled]] = []
    for shift in [None, *shifts]:
        indices = [i for i in base if measures[i].period_shift == shift]
        if not indices:
            continue
        period = _shifted(spec.period, shift) if shift and spec.period else spec.period
        side = spec.model_copy(
            update={
                "measures": [
                    measures[i].model_copy(update={"period_shift": None}) for i in indices
                ],
                "period": period,
                "compare": [],
                "top_per_group": None,
                "offset": 0,
                "order": "none",
            }
        )
        compiled = _inner(snapshot, side)
        parts.append((shift, indices, compiled))
        notes.extend(n for n in compiled.notes if n not in notes)
        if shift and period:
            name = "직전 기간" if shift == "previous" else "1년 전"
            notes.append(f"{name}은 {period.start}~{period.end}로 계산했습니다.")

    count = len(spec.dimensions)
    aliases = [f"s{k}" for k in range(len(parts))]
    first = parts[0][2]
    name_columns = {d: c for _, _, p in parts for d, c in p.name_columns.items()}
    code_columns = {d: c for _, _, p in reversed(parts) for d, c in p.code_columns.items()}

    def merged(column: str, among: list[str]) -> str:
        if len(parts) == 1:
            return f"{among[0]}.{ident(column)}"
        values = ", ".join(f"CAST({a}.{ident(column)} AS VARCHAR)" for a in among)
        return f"coalesce({values})" if len(among) > 1 else values

    source = f"({first.sql}) {aliases[0]}"
    filled = any(d.fill for d in spec.dimensions)
    if filled:
        # Every period between the first and the last, those without rows as zero.
        only = spec.dimensions[0]
        if count != 1 or not only.time_grain or len(parts) != 1:
            raise CompileError("빈 구간 채우기는 시간 기준 하나로만 나눌 때 합니다.")
        rows = aliases[0]
        source = (
            f"({_calendar(only.time_grain, spec.period, first.sql)}) c "
            f"LEFT JOIN ({first.sql}) {rows} ON CAST({rows}.{ident('d0')} AS DATE) = c.d"
        )
    for k in range(1, len(parts)):
        before = aliases[:k]
        if count:
            on = " AND ".join(
                f"coalesce({merged(f'd{i}', before)}, {_MISSING}) = "
                f"coalesce(CAST({aliases[k]}.{ident(f'd{i}')} AS VARCHAR), {_MISSING})"
                for i in range(count)
            )
            source += f" FULL OUTER JOIN ({parts[k][2].sql}) {aliases[k]} ON {on}"
        else:
            source += f" CROSS JOIN ({parts[k][2].sql}) {aliases[k]}"

    dims: list[str] = []
    for i in range(count):
        dims.append(f"d{i}")
        if f"d{i}" in name_columns:
            dims.append(f"d{i}_name")
    level1 = [f"{merged(d, aliases)} AS {ident(d)}" for d in dims]
    if filled:
        level1 = [f"c.d AS {ident('d0')}"]
    for k, (_, indices, _) in enumerate(parts):
        level1 += [
            (
                f"coalesce({aliases[k]}.{ident(f'm{j}')}, 0) AS {ident(f'b{i}')}"
                if filled
                else f"{aliases[k]}.{ident(f'm{j}')} AS {ident(f'b{i}')}"
            )
            for j, i in enumerate(indices)
        ]

    def window(extra: str = "", within: int | None = None) -> str:
        """OVER the groups: along time for time-ordered figures, else the whole."""
        if extra == "time":
            others = [ident(f"d{i}") for i in range(count) if i != time_at]
            partition = f"PARTITION BY {', '.join(others)} " if others else ""
            return f"OVER ({partition}ORDER BY {ident(f'd{time_at}')}"
        if within is not None:
            return f"OVER (PARTITION BY {ident(f'd{within}')})"
        return "OVER ()"

    def b(i: int) -> str:
        return ident(f"b{i}")

    level2 = [ident(d) for d in dims]
    for index, m in enumerate(measures):
        d = m.derive
        if d is None:
            level2.append(f"{b(index)} AS {ident(f'm{index}')}")
            continue
        of, other = b(d.of), b(d.other) if d.other is not None else None
        if d.op == "difference":
            value = f"{of} - {other}"
        elif d.op == "sum":
            value = f"{of} + {other}"
        elif d.op == "ratio":
            value = f"CAST({of} AS DOUBLE) / nullif({other}, 0)"
        elif d.op == "change_rate" and other:
            value = f"(CAST({of} AS DOUBLE) - {other}) / nullif({other}, 0)"
        elif d.op == "change_rate":
            before = f"lag({of}) {window('time')})"
            value = f"(CAST({of} AS DOUBLE) - {before}) / nullif({before}, 0)"
        elif d.op == "share":
            if d.within is not None and not 0 <= d.within < count:
                raise CompileError(f"{m.label}: 비중을 셀 그룹이 없는 기준입니다.")
            if d.within is not None and count < 2:
                # Each group of the only breakdown holds one row: every share is 100%.
                raise CompileError(
                    f"{m.label}: 유일한 기준 안에서 비중을 세면 모두 100%입니다. 전체 대비 "
                    "비중이면 within을 비우세요."
                )
            value = f"CAST({of} AS DOUBLE) / nullif(sum({of}) {window(within=d.within)}, 0)"
        elif d.op == "running_total":
            value = f"sum({of}) {window('time')} ROWS UNBOUNDED PRECEDING)"
        elif d.op == "moving_average":
            if not d.periods or d.periods < 1:
                raise CompileError(f"{m.label}: 이동 평균에는 행 수(periods)가 필요합니다.")
            value = (
                f"avg({of}) {window('time')} ROWS BETWEEN {d.periods - 1} PRECEDING "
                "AND CURRENT ROW)"
            )
        else:  # previous
            value = f"lag({of}) {window('time')})"
        level2.append(f"{value} AS {ident(f'm{index}')}")

    outputs = [*(ident(d) for d in dims), *(ident(f"m{i}") for i in range(len(measures)))]
    # Columns named, never *: a person kept from some columns is refused any *.
    level3 = ", ".join(outputs)
    top = spec.top_per_group
    if top:
        if not 0 <= top.dimension < count or not 0 <= top.measure < len(measures):
            raise CompileError("그룹별 상위 조건이 없는 기준이나 측정값을 가리킵니다.")
        level3 += (
            f", row_number() OVER (PARTITION BY {ident(f'd{top.dimension}')} "
            f"ORDER BY {ident(f'm{top.measure}')} DESC NULLS LAST) AS rn"
        )
        notes.append(
            f"{spec.dimensions[top.dimension].label}마다 {measures[top.measure].label} "
            f"상위 {top.n}개만 남겼습니다."
        )
    conditions = [f"rn <= {top.n}"] if top else []
    for c in spec.compare:
        if not 0 <= c.measure < len(measures) or (
            c.other is not None and not 0 <= c.other < len(measures)
        ):
            raise CompileError("비교 조건이 없는 측정값을 가리킵니다.")
        if (c.other is None) == (c.value is None):
            raise CompileError("비교 조건에는 다른 측정값이나 숫자 하나가 필요합니다.")
        right = ident(f"m{c.other}") if c.other is not None else repr(c.value)
        conditions.append(f"{ident(f'm{c.measure}')} {_COMPARE.get(c.op, c.op)} {right}")
        said = measures[c.other].label if c.other is not None else f"{c.value:g}"
        notes.append(f"{measures[c.measure].label} {c.op} {said}인 경우만 남겼습니다.")

    sql = (
        f"SELECT {', '.join(outputs)} FROM (SELECT {level3} FROM "
        f"(SELECT {', '.join(level2)} FROM (SELECT {', '.join(level1)} FROM {source}) b) v) w"
    )
    if conditions:
        sql += f" WHERE {' AND '.join(conditions)}"
    if time_at is not None:
        sql += f" ORDER BY {dims.index(f'd{time_at}') + 1} ASC"
    elif top:
        # Each group's first n together, best first.
        sql += (
            f" ORDER BY {dims.index(f'd{top.dimension}') + 1} ASC, "
            f"{len(dims) + top.measure + 1} DESC NULLS LAST"
        )
    elif spec.order != "none" and count:
        sql += f" ORDER BY {len(dims) + 1} {spec.order.upper()} NULLS LAST"
    if spec.offset:
        sql += f" OFFSET {spec.offset}"
    sql += f" LIMIT {spec.limit}"
    try:
        sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError as error:
        raise CompileError(f"만든 SQL의 문법이 올바르지 않습니다: {error}") from error
    return Compiled(
        sql=sql,
        base_table=first.base_table,
        notes=notes,
        code_columns={d: c for d, c in code_columns.items() if d not in name_columns},
        name_columns=name_columns,
    )
