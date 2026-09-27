"""How many subjects reach each step of an ordered sequence of rows (a sign-up, a first
login, a first purchase), each step reached after the one before it; the steps' rows
may lie in different tables (a sign-up among the players, a purchase among purchases).

A subject reaches the first step at its first row there, and each step after at its
first row since it reached the one before; a row only before the step before is not
reached in order. A step that is an earlier one again (a second purchase, a view after
a signup after a view) is a later row than that step's, so one row is never two steps.
A step written as a day (a DATE) is reached on the day of the step before, and not
before it. Each table's rules and the question's period hold for its rows, as for any
figure.
"""

from sqlglot import exp

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.knowledge.sql import (
    column_type,
    condition,
    exclusions,
    inherited_exclusion_conditions,
)
from knoria_core.query.compiler.dates import as_time, within
from knoria_core.query.compiler.knowledge import has_column, table_label
from knoria_core.query.compiler.result import Compiled, CompileError
from knoria_core.query.notes import Note, note
from knoria_core.query.spec import QuerySpec
from knoria_core.sqltree import (
    Names,
    aliased,
    all_of,
    cast,
    fragment,
    number,
    render,
    string,
    subquery,
)
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref


def compile_funnel(snapshot: KnowledgeSnapshot, spec: QuerySpec, names: Names) -> Compiled:
    funnel = spec.funnel
    assert funnel is not None
    if spec.dimensions:
        raise CompileError("퍼널을 다른 기준으로 나누는 것은 아직 지원하지 않습니다.")
    if spec.rows_in:
        raise CompileError("퍼널의 대상을 다른 테이블의 행으로 거르는 것은 아직 지원하지 않습니다.")
    step_tables = {(s.table or funnel.table) for s in funnel.steps}
    stray = [f for f in spec.filters if f.table not in step_tables]
    if stray:
        raise CompileError(
            "퍼널의 조건은 단계 테이블의 컬럼에만 겁니다: "
            + ", ".join(f"{f.table}.{f.column}" for f in stray)
        )
    ctes: list[tuple[str, exp.Select]] = []
    used: list[str] = []
    notes: list[Note] = []
    # Each step's CTE, by the rows it reads (its table and filters): the latest one.
    seen: dict[tuple[str, str], str] = {}
    prior: str | None = None  # the step before's CTE
    prior_by_day = True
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
            *exclusions(snapshot, table, alias),
            *inherited_exclusion_conditions(snapshot, table, alias, names),
        ]
        conditions = step.filters + [f for f in spec.filters if f.table == table.id]
        for c in conditions:
            if c.table != table.id:
                raise CompileError(
                    f"{step.label}: 단계의 조건은 그 단계 테이블의 컬럼이어야 합니다."
                )
            where.append(condition(table, c.column, c.op, c.value, ref=col(alias, c.column)))
        if spec.period:
            where.append(within(table, alias, time, spec.period.start, spec.period.end))
        # Times of every table compared alike, as timestamps.
        moment = as_time(table, time, col(alias, time))
        by_day = column_type(table, time).lower() == "date"
        key = cast(col(alias, subject), "VARCHAR")
        first = fragment("min(:m)", m=moment)
        name = names("f")
        rows = (table.id, repr(sorted((c.column, c.op, str(c.value)) for c in conditions)))
        # Each CTE joined, and on what: the step before, and the earlier step it repeats.
        joins: dict[str, list[exp.Expression]] = {}
        if prior is not None:
            if by_day and not prior_by_day:
                # A day's row is on the day of the step before, if not after its time:
                # reached then, never before it.
                since = fragment("CAST(:s AS DATE)", s=col(prior, "s"))
                after = exp.GTE(this=cast(col(alias, time), "DATE"), expression=since)
                first = fragment("greatest(:f, min(:s))", f=first, s=col(prior, "s"))
                notes.append(note("funnel.same_day", step=step.label))
            else:
                after = exp.GTE(this=moment.copy(), expression=col(prior, "s"))
            joins[prior] = [exp.EQ(this=key.copy(), expression=col(prior, "k")), after]
        again = seen.get(rows)
        if again is not None:
            # The same rows as an earlier step: a later row than that step's own.
            joins.setdefault(again, [exp.EQ(this=key.copy(), expression=col(again, "k"))])
            joins[again].append(exp.GT(this=moment.copy(), expression=col(again, "s")))
        reached = exp.select(exp.alias_(key, "k"), exp.alias_(first, "s")).from_(
            table_ref(table.database, table.name, alias)
        )
        for cte, on in joins.items():
            reached = reached.join(exp.to_table(cte), on=all_of(on))
        ctes.append((name, reached.where(all_of(where)).group_by(number(1))))
        seen[rows] = prior = name
        prior_by_day = by_day
        used.append(table_label(snapshot, table.id))
    counts = (
        exp.union(
            *(
                exp.select(
                    aliased(number(i), "i"),
                    aliased(string(step.label), "label"),
                    exp.alias_(fragment("count(*)"), "n"),
                ).from_(exp.to_table(name))
                for i, (step, (name, _)) in enumerate(zip(funnel.steps, ctes, strict=True), start=1)
            ),
            distinct=False,
        )
        if len(funnel.steps) > 1
        else exp.select(
            aliased(number(1), "i"),
            aliased(string(funnel.steps[0].label), "label"),
            exp.alias_(fragment("count(*)"), "n"),
        ).from_(exp.to_table(ctes[0][0]))
    )
    share = fragment("CAST(n AS DOUBLE) / nullif(first_value(n) OVER (ORDER BY i), 0)")
    query = (
        exp.select(col(None, "i"), col(None, "label"), col(None, "n"), share)
        .from_(subquery(counts, names("c")))
        .order_by(col(None, "i"))
    )
    for name, reached in ctes:
        query = query.with_(name, as_=reached)
    counted = spec.measures[0].label if spec.measures else "도달한 대상"
    tables = ", ".join(dict.fromkeys(used))
    return Compiled(
        sql=render(query),
        base_table=funnel.table,
        notes=[note("funnel.steps", tables=tables), *notes],
        labels=["순서", "단계", counted, "첫 단계 대비"],
    )
