"""How many subjects reach each step of an ordered sequence of rows (a sign-up, a first
login, a first purchase), each step reached after the one before it.

Each subject's first time at each step is taken; a subject reaches a step when it
reached every step before it and reached this one no earlier than the last. A step
reached only before the one before it is not reached in order. The table's rules and
the question's period and conditions hold as for any figure.
"""

import sqlglot

from knoria_core.analysis.profile import ident, literal
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.knowledge.sql import condition_sql, exclusion_sql, inherited_exclusion_sql
from knoria_core.query.compile import Compiled, CompileError, _period_sql, _table_label
from knoria_core.query.spec import QuerySpec


def compile_funnel(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> Compiled:
    funnel = spec.funnel
    assert funnel is not None
    if spec.dimensions:
        raise CompileError("퍼널을 다른 기준으로 나누는 것은 아직 지원하지 않습니다.")
    table = snapshot.table(funnel.table)
    for column in (funnel.subject, funnel.time):
        if not any(c.name == column for c in table.columns):
            raise CompileError(f"{funnel.table}에 없는 컬럼 {column}")
    alias = "t0"
    where = [*exclusion_sql(table, alias), *inherited_exclusion_sql(snapshot, table, alias)]
    for condition in spec.filters:
        if condition.table != table.id:
            raise CompileError("퍼널의 조건은 그 테이블의 컬럼이어야 합니다.")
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
        where.append(_period_sql(table, alias, funnel.time, spec.period.start, spec.period.end))
    moment = f"{alias}.{ident(funnel.time)}"
    firsts, reached = [], []
    for index, step in enumerate(funnel.steps, start=1):
        if not step.filters:
            raise CompileError(f"{step.label}: 단계를 가리키는 조건이 필요합니다.")
        conditions = []
        for condition in step.filters:
            if condition.table != table.id:
                raise CompileError(f"{step.label}: 단계의 조건은 퍼널 테이블의 컬럼이어야 합니다.")
            conditions.append(
                condition_sql(
                    table,
                    condition.column,
                    condition.op,
                    condition.value,
                    ref=f"{alias}.{ident(condition.column)}",
                )
            )
        firsts.append(f"min(CASE WHEN {' AND '.join(conditions)} THEN {moment} END) AS s{index}")
        order = [f"s{i} >= s{i - 1}" for i in range(2, index + 1)]
        reached.append(" AND ".join([f"s{i} IS NOT NULL" for i in range(1, index + 1)] + order))
    each = (
        f"SELECT {alias}.{ident(funnel.subject)} AS k, {', '.join(firsts)} "
        f"FROM {ident(table.database)}.{ident(table.name)} {alias}"
        + (f" WHERE {' AND '.join(where)}" if where else "")
        + " GROUP BY 1"
    )
    steps = ", ".join(
        f"({i}, {literal(step.label)})" for i, step in enumerate(funnel.steps, start=1)
    )
    which = " ".join(f"WHEN {i} THEN {r}" for i, r in enumerate(reached, start=1))
    sql = (
        "SELECT i, label, n, CAST(n AS DOUBLE) / nullif(first_value(n) OVER (ORDER BY i), 0) "
        f"FROM (SELECT u.i, u.label, count_if(CASE u.i {which} END) AS n FROM ({each}) f "
        f"CROSS JOIN (VALUES {steps}) AS u(i, label) GROUP BY 1, 2) ORDER BY i"
    )
    try:
        sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError as error:
        raise CompileError(f"만든 SQL의 문법이 올바르지 않습니다: {error}") from error
    counted = spec.measures[0].label if spec.measures else "도달한 대상"
    return Compiled(
        sql=sql,
        base_table=table.id,
        notes=[
            f"{_table_label(snapshot, table.id)}에서 대상({funnel.subject})마다 단계별로 처음 한 "
            "때를 보고, 앞 단계 뒤에 한 단계만 도달로 셌습니다."
        ],
        labels=["순서", "단계", counted, "첫 단계 대비"],
    )
