"""Compile a QuerySpec to one SQL statement, deterministically, as a sqlglot tree.

- The base table is the table of the measures (single.py); measures of different tables
  are each computed on their own and met on the breakdown (across.py).
- Figures made after aggregating (derived, moved in time, compared, n per group, filled
  in) wrap the aggregated query (post.py); a query over another aggregates the rows the
  inner one made (over.py); a funnel counts subjects step by step (funnel.py).
- Whether a subject has rows in another table is one notion, used as a condition, a
  breakdown or a figure's own condition (elsewhere.py).
"""

from dataclasses import replace

from sqlglot import exp

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.knowledge.sql import JoinDayMismatch, LiteralError, row_rules, without_hidden_rules
from knoria_core.query.alike_tables import alike_tables
from knoria_core.query.code_values import ValueUnchecked, unchecked_values
from knoria_core.query.compiler.across import across_query, measure_parts
from knoria_core.query.compiler.elsewhere import one_partition_note
from knoria_core.query.compiler.fields import refuse_left_out
from knoria_core.query.compiler.funnel import compile_funnel
from knoria_core.query.compiler.knowledge import (
    join_path,
    kept_without_value,
    measure_tables,
    named_period,
    refuse_unknown_tables,
)
from knoria_core.query.compiler.order import newest_kept
from knoria_core.query.compiler.over import over_query
from knoria_core.query.compiler.post import needs_post, post_query
from knoria_core.query.compiler.result import Compiled, CompileError, refused_value
from knoria_core.query.compiler.single import OneTable
from knoria_core.query.contradiction import contradiction, in_spec
from knoria_core.query.key_days import KeyConditionRefused, as_period
from knoria_core.query.over_columns import OverColumnMisnamed, misnamed_over_columns
from knoria_core.query.plan_only import plan_only
from knoria_core.query.spec import QuerySpec, RelativePeriod
from knoria_core.query.sticky import problems as reading_problems
from knoria_core.query.sticky import readings_said
from knoria_core.sqltree import Names, render

__all__ = ["CompileError", "Compiled", "compile_spec", "join_path", "measure_tables"]


def compile_spec(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None = None
) -> Compiled:
    """`question`: the words asked, which check a value a condition compares a named
    code with when they say it (code_values.py); none, only the knowledge does. A
    construct only the plan answers (plan_only.py) is refused, never read past."""
    if spec.period_relative is not None or isinstance(spec.period, RelativePeriod):
        # Its days are found once, on the answer path (relative_days.resolved); a period
        # given as a relative one (the plan's PlanSpec) is no days phase 1 can read.
        raise CompileError("period.relative_unresolved")
    try:
        # A dated partition key's day written as a condition is its period (key_days).
        spec = as_period(snapshot, spec)
    except KeyConditionRefused as error:
        raise CompileError(error.code, said=str(error)) from error
    asked = in_spec(snapshot, spec)
    if asked is not None:
        raise CompileError("spec.contradiction", column=asked)
    key = plan_only(spec)
    if key is not None:
        raise CompileError("spec.plan_only", field=key)
    for code, values in reading_problems(snapshot, spec):
        # A value held on day after day read with no reading said, or one said of a
        # value that takes none: sent back with the two readings (query/sticky.py).
        raise CompileError(code, **values)
    refuse_left_out(spec)
    try:
        ignored = misnamed_over_columns(spec)
    except OverColumnMisnamed as error:
        # A query over another names the inner rows' columns: the right form, said.
        raise CompileError(error.code, **error.params) from error
    refuse_unknown_tables(snapshot, spec)
    try:
        unnamed = unchecked_values(snapshot, spec, question)
    except ValueUnchecked as error:
        # A code compared with a value guessed for a name: another thing's figures.
        raise CompileError(error.code, **error.params) from error
    try:
        compiled = _compile(snapshot, spec, Names())
        if any(row_rules(snapshot, t).hidden for t in snapshot.tables):
            # Everything the spec asks for, checked against the person's scope: the same
            # query without the rules only the compiler writes.
            checked = _compile(without_hidden_rules(snapshot), spec, Names())
            points = [
                replace(p, checked_sql=c.sql)
                for p, c in zip(compiled.points, checked.points, strict=True)
            ]
            compiled = replace(compiled, checked_sql=checked.sql, points=points)
    except LiteralError as error:
        # A value that does not fit its column (a word for a number), or no value at all:
        # sent back, not run.
        raise refused_value(error) from error
    except JoinDayMismatch as error:
        # Two days not written alike meet no row: refused, never joined to nothing.
        raise CompileError(
            error.code,
            join=error.join.id,
            child=error.child or "형식 모름",
            parent=error.parent or "형식 모름",
        ) from error
    notes = one_partition_note(
        [
            *compiled.notes,
            *kept_without_value(snapshot, spec),
            *unnamed,
            *ignored,
            *alike_tables(snapshot, spec, question),
            *readings_said(snapshot, spec),
        ]
    )
    column = contradiction(compiled.sql)
    if column is not None:
        # Two values one column cannot hold at once: no row answers it, and a figure would
        # be 0 with no word of why (contradiction.py).
        # contradiction.in_spec refused it before SQL (the plan's I17 alike): two values the
        # SQL requires of one column at once are the compiler's mistake, never a refusal.
        raise AssertionError(f"{column}: two values required at once")
    return replace(compiled, notes=notes)


def _finished(built: tuple[exp.Select, Compiled]) -> Compiled:
    query, said = built
    return replace(said, sql=render(query), newest_kept=newest_kept(query))


def _aggregated(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, names: Names, *, inner: bool = False
) -> tuple[exp.Select, Compiled]:
    """The measures aggregated by the breakdown, unordered and unlimited: a part of a
    query around it. `inner`: an inner query (over), whose rows are the subjects of a
    statistic (post.prefilter_keeps_groups)."""
    parts = measure_parts(snapshot, spec)
    if len(parts) > 1 or parts[0][1]:
        return across_query(snapshot, spec, parts, names, whole=False, inner=inner)
    table = OneTable(snapshot, spec, parts[0][0], names, part=True, inner=inner)
    query = table.build()
    return query, table.compiled(query)


def _parts(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, names: Names
) -> tuple[exp.Select, Compiled]:
    """What figures made after aggregating are made from."""
    if spec.over is not None:
        return over_query(
            snapshot,
            spec,
            names,
            lambda inner: _aggregated(snapshot, inner, names, inner=True),
            part=True,
        )
    return _aggregated(snapshot, spec, names)


def _compile(snapshot: KnowledgeSnapshot, spec: QuerySpec, names: Names) -> Compiled:
    if spec.answerable and spec.funnel is not None:
        return compile_funnel(snapshot, spec, names)
    if not spec.answerable or not (spec.measures or spec.dimensions):
        if spec.reason:
            raise CompileError("answer.unanswerable", reason=spec.reason)
        raise CompileError("answer.nothing")
    if not spec.measures:
        # Which ones, not how many: the breakdown's own values, listed.
        if spec.over is not None:
            raise CompileError("over.rows_unsupported")
        named_period(snapshot, spec, [spec.dimensions[0].table])
        table = OneTable(snapshot, spec, spec.dimensions[0].table, names)
        return table.compiled(table.build())
    computed = [m.model_dump(exclude={"label"}) for m in spec.measures]
    if any(m in computed[:i] for i, m in enumerate(computed)):
        raise CompileError("measure.duplicate")
    if needs_post(spec):
        # Figures made after aggregating: derived, moved in time, compared, n per group.
        return _finished(
            post_query(snapshot, spec, names, lambda side: _parts(snapshot, side, names))
        )
    if spec.over is not None:
        # A query over another: the inner one first, its rows aggregated again.
        return _finished(
            over_query(
                snapshot, spec, names, lambda inner: _aggregated(snapshot, inner, names, inner=True)
            )
        )
    parts = measure_parts(snapshot, spec)
    if len(parts) > 1 or parts[0][1]:
        # Figures kept in different tables, or bucketed by different dates of one, meet
        # on their breakdown (drill-across).
        return _finished(across_query(snapshot, spec, parts, names))
    table = OneTable(snapshot, spec, parts[0][0], names)
    return table.compiled(table.build())
