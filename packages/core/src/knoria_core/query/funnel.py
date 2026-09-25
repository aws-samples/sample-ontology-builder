"""How many subjects reach each step of an ordered sequence of rows (a sign-up, a first
login, a first purchase), each step reached after the one before it; the steps' rows
may lie in different tables (a sign-up among the players, a purchase among purchases).

Each subject's first time at each step is taken; a subject reaches a step when it
reached every step before it and reached this one no earlier than the last. A step
reached only before the one before it is not reached in order. Each table's rules and
the question's period hold for its rows, as for any figure.
"""

import sqlglot

from knoria_core.analysis.profile import ident, literal
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.knowledge.sql import condition_sql, exclusion_sql, inherited_exclusion_sql
from knoria_core.query.compile import (
    Compiled,
    CompileError,
    _as_time,
    _period_sql,
    _table_label,
)
from knoria_core.query.spec import QuerySpec


def compile_funnel(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> Compiled:
    funnel = spec.funnel
    assert funnel is not None
    if spec.dimensions:
        raise CompileError("퍼널을 다른 기준으로 나누는 것은 아직 지원하지 않습니다.")
    firsts: list[str] = []
    used: list[str] = []
    for index, step in enumerate(funnel.steps, start=1):
        table = snapshot.table(step.table or funnel.table)
        subject = step.subject or funnel.subject
        time = step.time or (funnel.time if table.id == funnel.table else None)
        if time is None:
            raise CompileError(
                f"{step.label}: 다른 테이블의 단계에는 그 테이블의 시간 컬럼이 필요합니다."
            )
        for column in (subject, time):
            if not any(c.name == column for c in table.columns):
                raise CompileError(f"{step.label}: {table.id}에 없는 컬럼 {column}")
        alias = f"t{index}"
        where = [
            f"{alias}.{ident(subject)} IS NOT NULL",
            *exclusion_sql(table, alias),
            *inherited_exclusion_sql(snapshot, table, alias),
        ]
        for condition in step.filters + [f for f in spec.filters if f.table == table.id]:
            if condition.table != table.id:
                raise CompileError(
                    f"{step.label}: 단계의 조건은 그 단계 테이블의 컬럼이어야 합니다."
                )
            where.append(
                condition_sql(
                    table,
                    condition.column,
                    condition.op,
                    condition.value,
                    ref=f"{alias}.{ident(condition.column)}",
                )
            )
        if spec.period:
            where.append(_period_sql(table, alias, time, spec.period.start, spec.period.end))
        # Times of every table compared alike, as timestamps.
        moment = _as_time(table, time, f"{alias}.{ident(time)}")
        firsts.append(
            f"(SELECT {alias}.{ident(subject)} AS k, min({moment}) AS s "
            f"FROM {ident(table.database)}.{ident(table.name)} {alias} "
            f"WHERE {' AND '.join(where)} GROUP BY 1) f{index}"
        )
        used.append(_table_label(snapshot, table.id))
    # Every subject that reached the first step, with its first time at each.
    joined = firsts[0] + "".join(
        f" LEFT JOIN {first} ON f{i}.k = f1.k" for i, first in enumerate(firsts[1:], start=2)
    )
    times = ", ".join(f"f{i}.s AS s{i}" for i in range(1, len(firsts) + 1))
    reached = [
        " AND ".join(
            [f"s{i} IS NOT NULL" for i in range(1, n + 1)]
            + [f"s{i} >= s{i - 1}" for i in range(2, n + 1)]
        )
        for n in range(1, len(firsts) + 1)
    ]
    steps = ", ".join(
        f"({i}, {literal(step.label)})" for i, step in enumerate(funnel.steps, start=1)
    )
    which = " ".join(f"WHEN {i} THEN {r}" for i, r in enumerate(reached, start=1))
    sql = (
        "SELECT i, label, n, CAST(n AS DOUBLE) / nullif(first_value(n) OVER (ORDER BY i), 0) "
        f"FROM (SELECT u.i, u.label, count_if(CASE u.i {which} END) AS n "
        f"FROM (SELECT f1.k, {times} FROM {joined}) f "
        f"CROSS JOIN (VALUES {steps}) AS u(i, label) GROUP BY 1, 2) ORDER BY i"
    )
    try:
        sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError as error:
        raise CompileError(f"만든 SQL의 문법이 올바르지 않습니다: {error}") from error
    counted = spec.measures[0].label if spec.measures else "도달한 대상"
    tables = ", ".join(dict.fromkeys(used))
    return Compiled(
        sql=sql,
        base_table=funnel.table,
        notes=[
            f"{tables}에서 대상마다 단계별로 처음 한 때를 보고, "
            "앞 단계 뒤에 한 단계만 도달로 셌습니다."
        ],
        labels=["순서", "단계", counted, "첫 단계 대비"],
    )
