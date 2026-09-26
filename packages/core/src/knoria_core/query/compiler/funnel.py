"""How many subjects reach each step of an ordered sequence of rows (a sign-up, a first
login, a first purchase), each step reached after the one before it; the steps' rows
may lie in different tables (a sign-up among the players, a purchase among purchases).

Each subject's first time at each step is taken; a subject reaches a step when it
reached every step before it and reached this one no earlier than the last. A step
reached only before the one before it is not reached in order. Each table's rules and
the question's period hold for its rows, as for any figure.
"""

from sqlglot import exp

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.knowledge.sql import condition, exclusions, inherited_exclusion_conditions
from knoria_core.query.compiler.dates import as_time, within
from knoria_core.query.compiler.knowledge import has_column, table_label
from knoria_core.query.compiler.result import Compiled, CompileError
from knoria_core.query.spec import QuerySpec
from knoria_core.sqltree import Names, aliased, all_of, fragment, number, render, string, subquery
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref


def compile_funnel(snapshot: KnowledgeSnapshot, spec: QuerySpec, names: Names) -> Compiled:
    funnel = spec.funnel
    assert funnel is not None
    if spec.dimensions:
        raise CompileError("퍼널을 다른 기준으로 나누는 것은 아직 지원하지 않습니다.")
    firsts: list[tuple[str, exp.Select]] = []
    used: list[str] = []
    for step in funnel.steps:
        table = snapshot.table(step.table or funnel.table)
        subject = step.subject or funnel.subject
        time = step.time or (funnel.time if table.id == funnel.table else None)
        if time is None:
            raise CompileError(
                f"{step.label}: 다른 테이블의 단계에는 그 테이블의 시간 컬럼이 필요합니다."
            )
        for c in (subject, time):
            try:
                has_column(snapshot, table.id, c)
            except CompileError:
                raise CompileError(f"{step.label}: {table.id}에 없는 컬럼 {c}") from None
        alias = names("t")
        where: list[exp.Expression] = [
            exp.not_(exp.Is(this=col(alias, subject), expression=exp.Null())),
            *exclusions(table, alias),
            *inherited_exclusion_conditions(snapshot, table, alias),
        ]
        for c in step.filters + [f for f in spec.filters if f.table == table.id]:
            if c.table != table.id:
                raise CompileError(
                    f"{step.label}: 단계의 조건은 그 단계 테이블의 컬럼이어야 합니다."
                )
            where.append(condition(table, c.column, c.op, c.value, ref=col(alias, c.column)))
        if spec.period:
            where.append(within(table, alias, time, spec.period.start, spec.period.end))
        # Times of every table compared alike, as timestamps.
        moment = as_time(table, time, col(alias, time))
        first = (
            exp.select(
                exp.alias_(col(alias, subject), "k"), exp.alias_(fragment("min(:m)", m=moment), "s")
            )
            .from_(table_ref(table.database, table.name, alias))
            .where(all_of(where))
            .group_by(number(1))
        )
        firsts.append((names("f"), first))
        used.append(table_label(snapshot, table.id))
    # Every subject that reached the first step, with its first time at each.
    lead, _ = firsts[0]
    reached = exp.select(
        col(lead, "k"), *(aliased(col(f, "s"), f"s{i}") for i, (f, _) in enumerate(firsts, start=1))
    ).from_(subquery(firsts[0][1], lead))
    for f, query in firsts[1:]:
        reached = reached.join(
            subquery(query, f),
            on=exp.EQ(this=col(f, "k"), expression=col(lead, "k")),
            join_type="LEFT",
        )
    conditions = [
        all_of(
            [
                exp.not_(exp.Is(this=col(None, f"s{i}"), expression=exp.Null()))
                for i in range(1, n + 1)
            ]
            + [
                exp.GTE(this=col(None, f"s{i}"), expression=col(None, f"s{i - 1}"))
                for i in range(2, n + 1)
            ]
        )
        for n in range(1, len(firsts) + 1)
    ]
    which = exp.Case(
        this=col("u", "i"),
        ifs=[exp.If(this=number(i), true=c) for i, c in enumerate(conditions, start=1)],
    )
    steps = exp.Values(
        expressions=[
            exp.Tuple(expressions=[number(i), string(step.label)])
            for i, step in enumerate(funnel.steps, start=1)
        ],
        alias=exp.TableAlias(
            this=exp.to_identifier("u"),
            columns=[exp.to_identifier("i"), exp.to_identifier("label")],
        ),
    )
    counts = (
        exp.select(
            col("u", "i"), col("u", "label"), exp.alias_(fragment("count_if(:c)", c=which), "n")
        )
        .from_(subquery(reached, "f"))
        .join(steps, join_type="CROSS")
        .group_by(number(1), number(2))
    )
    share = fragment("CAST(n AS DOUBLE) / nullif(first_value(n) OVER (ORDER BY i), 0)")
    query = (
        exp.select(col(None, "i"), col(None, "label"), col(None, "n"), share)
        .from_(exp.Subquery(this=counts))
        .order_by(col(None, "i"))
    )
    counted = spec.measures[0].label if spec.measures else "도달한 대상"
    tables = ", ".join(dict.fromkeys(used))
    return Compiled(
        sql=render(query),
        base_table=funnel.table,
        notes=[
            f"{tables}에서 대상마다 단계별로 처음 한 때를 보고, "
            "앞 단계 뒤에 한 단계만 도달로 셌습니다."
        ],
        labels=["순서", "단계", counted, "첫 단계 대비"],
    )
