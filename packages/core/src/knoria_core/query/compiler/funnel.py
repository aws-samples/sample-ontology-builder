"""How many subjects reach each step of an ordered sequence of rows (a sign-up, a first
login, a first purchase), each step reached after the one before it; the steps' rows
may lie in different tables (a sign-up among the players, a purchase among purchases).

A subject reaches the first step at its first row there, and each step after at its
first row since it reached the one before; a row only before the step before is not
reached in order. A row one step took is no later step's, whatever their conditions
(an event, then a purchase: a first event that is a purchase is not the purchase after
it); another row at the same moment is. A step that is an earlier one again (a first
purchase, then a repeat purchase) is reached only after it: a row strictly later than
the one that step took, not another row of its moment, since an order's items are rows
of one moment and one order is not a purchase and a repeat. A step is an earlier one
again when it reads the same table, subject and time under the same conditions however
written (`=` of several values is `in`, the values in any order); steps of one table
under other conditions (a view, then a sign-up) take another row of the same moment or
later. Rows of one moment are told apart and ordered by what the steps read of them (the
subject, the time, the steps' conditions' columns), in the table's column order: rows
alike in all of it are the same to every step, and an answer is of the columns it reads,
never of another (a verified key, a column the question does not name). A step
written as a day (a DATE) is reached on the day of the step before, and not before it:
of the step before's moment only its day is compared, a time carried from a step before
that one too, and a day step again is a later day. Each table's rules and the question's
period hold for its rows, as for any figure.
"""

from sqlglot import exp

from knoria_core.knowledge.model import KnowledgeSnapshot, TableKnowledge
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
from knoria_core.query.spec import QuerySpec, Step
from knoria_core.sqltree import (
    Names,
    aliased,
    all_of,
    any_of,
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
        raise CompileError("funnel.fields", fields="dimensions")
    if spec.rows_in:
        raise CompileError("funnel.fields", fields="rows_in")
    step_tables = {(s.table or funnel.table) for s in funnel.steps}
    stray = [f for f in spec.filters if f.table not in step_tables]
    if stray:
        raise CompileError("funnel.filter_table", table=stray[0].table)
    read: list[tuple[Step, TableKnowledge, str, str]] = []
    for step in funnel.steps:
        table = snapshot.table(step.table or funnel.table)
        subject = step.subject or funnel.subject
        time = step.time or (funnel.time if table.id == funnel.table else None)
        if time is None:
            raise CompileError("funnel.step_time", step=step.label)
        for c in (subject, time):
            try:
                has_column(snapshot, table.id, c)
            except CompileError:
                raise CompileError("column.unknown", table=table.id, column=c) from None
        for c in step.filters:
            if c.table != table.id:
                raise CompileError("funnel.step_filter", step=step.label, table=table.id)
        read.append((step, table, subject, time))
    ctes: list[tuple[str, exp.Select]] = []
    # Each table's rows, numbered once for every step that reads them.
    numbered: dict[str, str] = {}
    for table_id in dict.fromkeys(t.id for _, t, _, _ in read):
        name = names("r")
        ctes.append(
            (name, _numbered(snapshot, spec, [r for r in read if r[1].id == table_id], names))
        )
        numbered[table_id] = name
    steps: list[str] = []
    used: list[str] = []
    notes: list[Note] = []
    prior: str | None = None  # the step before's CTE
    timed = False  # whether a step before was written as a time
    for index, (step, table, subject, time) in enumerate(read):
        alias = names("t")
        where: list[exp.Expression] = [
            exp.not_(exp.Is(this=col(alias, subject), expression=exp.Null())),
            *(
                condition(table, c.column, c.op, c.value, ref=col(alias, c.column))
                for c in step.filters
            ),
        ]
        if spec.period:
            where.append(within(table, alias, time, spec.period.start, spec.period.end))
        # Times of every table compared alike, as timestamps.
        moment = as_time(table, time, col(alias, time))
        by_day = column_type(table, time).lower() == "date"
        key = cast(col(alias, subject), "VARCHAR")
        first = moment
        # Each step joined, and on what: the step before, and the rows earlier steps took.
        joins: dict[str, list[exp.Expression]] = {}
        if prior is not None:
            if by_day:
                # A day's row is on the day of the step before (its day, whatever time it
                # carries from a step before it), if not after its time: reached then,
                # never before it, and the time kept for the steps after.
                since = fragment("CAST(:s AS DATE)", s=col(prior, "s"))
                after = exp.GTE(this=cast(col(alias, time), "DATE"), expression=since)
                first = fragment("greatest(:f, :s)", f=moment, s=col(prior, "s"))
                if timed:
                    notes.append(note("funnel.same_day", step=step.label))
            else:
                after = exp.GTE(this=moment.copy(), expression=col(prior, "s"))
            joins[prior] = [exp.EQ(this=key.copy(), expression=col(prior, "k")), after]
        for earlier, (before, other, by, then) in zip(steps, read[:index], strict=False):
            if other.id != table.id:
                continue
            on = joins.setdefault(earlier, [exp.EQ(this=key.copy(), expression=col(earlier, "k"))])
            on.append(exp.NEQ(this=col(alias, "rid"), expression=col(earlier, "r")))
            if (by, then, _rows_of(before)) == (subject, time, _rows_of(step)):
                # The step again: after it, not another row of its moment (of its day).
                on.append(
                    exp.GT(
                        this=cast(col(alias, time), "DATE"),
                        expression=fragment("CAST(:s AS DATE)", s=col(earlier, "s")),
                    )
                    if by_day
                    else exp.GT(this=moment.copy(), expression=col(earlier, "s"))
                )
        rows = exp.select(
            exp.alias_(key, "k"),
            exp.alias_(first, "s"),
            exp.alias_(col(alias, "rid"), "r"),
            exp.alias_(
                exp.Window(
                    this=exp.RowNumber(),
                    partition_by=[key.copy()],
                    order=exp.Order(
                        expressions=[
                            exp.Ordered(this=first.copy()),
                            exp.Ordered(this=col(alias, "rid")),
                        ]
                    ),
                ),
                "n",
            ),
        ).from_(exp.to_table(numbered[table.id]).as_(alias))
        for cte, on in joins.items():
            rows = rows.join(exp.to_table(cte), on=all_of(on))
        name = names("f")
        # A subject's first row of the step: its moment and which row it was.
        reached = exp.select(col(None, "k"), col(None, "s"), col(None, "r")).from_(
            subquery(rows.where(all_of(where)), names("q"))
        )
        ctes.append((name, reached.where(exp.EQ(this=col(None, "n"), expression=number(1)))))
        steps.append(name)
        prior = name
        timed = timed or not by_day
        used.append(table_label(snapshot, table.id))
    counts = (
        exp.union(
            *(
                exp.select(
                    aliased(number(i), "i"),
                    aliased(string(step.label), "label"),
                    exp.alias_(fragment("count(*)"), "n"),
                ).from_(exp.to_table(name))
                for i, (step, name) in enumerate(zip(funnel.steps, steps, strict=True), start=1)
            ),
            distinct=False,
        )
        if len(funnel.steps) > 1
        else exp.select(
            aliased(number(1), "i"),
            aliased(string(funnel.steps[0].label), "label"),
            exp.alias_(fragment("count(*)"), "n"),
        ).from_(exp.to_table(steps[0]))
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


def _rows_of(step: Step) -> frozenset[tuple[str, str, tuple[str, ...]]]:
    """The rows a step's conditions hold for, however written: `=` of several values is
    `in`, and `!=` of several `not in`; the values in any order, a condition twice once."""
    rows: set[tuple[str, str, tuple[str, ...]]] = set()
    for c in step.filters:
        values = c.value if isinstance(c.value, list) else [c.value]
        op = {"=": "in", "!=": "not in"}.get(c.op, c.op)
        if op in {"in", "not in"}:
            values = sorted(set(values))
        elif op in {"is null", "is not null"}:
            values = []
        rows.add((c.column, op, tuple(values)))
    return frozenset(rows)


def _numbered(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    read: list[tuple[Step, TableKnowledge, str, str]],
    names: Names,
) -> exp.Select:
    """The rows of one table the steps read, the ones its rules and the question keep, each
    with a number that tells it from the others of its subject: by what the steps read of
    it, in the table's column order (rows alike in all of it are the same to every step,
    whichever each takes)."""
    table = read[0][1]
    alias = names("t")
    subjects = list(dict.fromkeys(subject for _, _, subject, _ in read))
    times = list(dict.fromkeys(time for _, _, _, time in read))
    own = [f for f in spec.filters if f.table == table.id]
    conditions = [*own, *(c for step, *_ in read for c in step.filters)]
    columns = list(dict.fromkeys([*subjects, *times, *(c.column for c in conditions)]))
    stepped = {*subjects, *times, *(c.column for step, *_ in read for c in step.filters)}
    # One subject's rows apart from the others', unless steps name different ones.
    apart = subjects[:1] if len(subjects) == 1 else []
    order = [c.name for c in table.columns if c.name in stepped and c.name not in apart]
    number_of = exp.Window(
        this=exp.RowNumber(),
        partition_by=[col(alias, c) for c in apart],
        order=exp.Order(
            expressions=[exp.Ordered(this=col(alias, c), nulls_first=False) for c in order]
        ),
    )
    kept: list[exp.Expression] = [
        *exclusions(snapshot, table, alias),
        *inherited_exclusion_conditions(snapshot, table, alias, names),
        *(condition(table, c.column, c.op, c.value, ref=col(alias, c.column)) for c in own),
    ]
    if spec.period:
        kept.append(
            any_of([within(table, alias, t, spec.period.start, spec.period.end) for t in times])
        )
    rows = exp.select(
        *(aliased(col(alias, c), c) for c in columns), exp.alias_(number_of, "rid")
    ).from_(table_ref(table.database, table.name, alias))
    where = all_of(kept)
    return rows.where(where) if where is not None else rows
