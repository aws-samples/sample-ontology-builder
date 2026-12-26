"""The rows a part of a query is read on, as a query over the same rows: those the select it stands
in keeps by its own FROM, joins and conditions, within the branches of a CASE and the FILTERs it
stands in, and where no other side of its condition settles it. What a figure leaves out is
counted on them by a query of its own (value_gaps, empty_items): the engine that ran the answer
counts it, nothing here reads a value.
"""

from collections.abc import Sequence
from typing import cast

from sqlglot import exp
from sqlglot.optimizer.scope import Scope


def reached(part: exp.Expr) -> list[exp.Expr] | None:
    """The conditions of the rows a part of a select is read on, beside its WHERE's others: of
    each branch of a CASE of the row's, and of each FILTER, it stands in; and, in a condition of
    several, those the other sides leave to it: one OR another that holds is held whatever it
    comes to ("no end date, or ended within 30 days"), and one AND another that does not, is not.
    None where it is no part of the rows kept (a join's condition), or another number stands in
    for one it lacks (COALESCE)."""
    found: list[exp.Expr] = []
    grouped = False  # an aggregate holds it: what is around that is of the groups
    at = part.parent
    while at is not None and not isinstance(at, exp.Select):
        if isinstance(at, exp.Join):
            return None
        if isinstance(at, exp.Filter) and part is at.this:
            found.append(at.expression.this.copy())
        elif not grouped and isinstance(at, exp.Coalesce):
            return None
        elif not grouped and isinstance(at, exp.If) and isinstance(at.parent, exp.Case):
            within, judged = at.parent, part is at.this
            found += _taken(within, at, judged)
            at = within
        elif not grouped and isinstance(at, exp.Case | exp.If):
            found += _taken(at, part, judged=False)
        elif not grouped and isinstance(at, exp.Or):
            found.append(_unless(at.expression if part is at.this else at.this))
        elif not grouped and isinstance(at, exp.And) and not _of_where(at):
            found.append((at.expression if part is at.this else at.this).copy())
        grouped = grouped or isinstance(at, exp.AggFunc)
        part, at = at, at.parent
    return found


def _unless(condition: exp.Expr) -> exp.Expr:
    """Where a condition does not hold, or is not known to."""
    held = exp.If(this=condition.copy(), true=exp.Literal.number(0))
    one = exp.Case(ifs=[held], default=exp.Literal.number(1))
    return exp.EQ(this=one, expression=exp.Literal.number(1))


def _of_where(condition: exp.Expr | None) -> bool:
    """Whether each side of an AND is one of its WHERE's own conditions, which its callers take."""
    while isinstance(condition, exp.And | exp.Paren):
        condition = condition.parent
    return isinstance(condition, exp.Where)


def _taken(case: exp.Case | exp.If, part: exp.Expr, judged: bool) -> list[exp.Expr]:
    """The condition of the rows a CASE (or an IF) reads `part` of on: one of its branches (its
    result; `judged`, the condition itself, read where no branch before it holds) or its default.
    None where every row does."""
    if part is case.this:
        return []
    if isinstance(case, exp.If):
        branches, at = [case], 0 if part is case.args.get("true") else 1
        operand = None
    else:
        branches = case.args.get("ifs") or []
        at = next((i for i, b in enumerate(branches) if b is part), len(branches))
        operand = case.args.get("this")
    if judged and at == 0:
        return []

    def branch(i: int, result: int) -> exp.If:
        return exp.If(this=branches[i].this.copy(), true=exp.Literal.number(result))

    before = [branch(i, 0) for i in range(at)]
    taken = at < len(branches) and not judged
    if taken:
        before.append(branch(at, 1))
    default = exp.Literal.number(0 if taken else 1)
    one = exp.Case(this=operand.copy() if operand is not None else None, ifs=before)
    one.set("default", default)
    return [exp.EQ(this=one, expression=exp.Literal.number(1))]


def over_rows(
    level: Scope, shown: Sequence[exp.Expr], kept: Sequence[exp.Expr]
) -> exp.Select | None:
    """A select of `shown` over the rows a query level reads (its FROM and joins) that hold
    `kept`. None where they are read for another query's row (correlated), or of nothing."""
    select = level.expression
    if level.external_columns or select.args.get("from_") is None:
        return None
    found = exp.select(*(part.copy() for part in shown))
    found.set("from_", select.args["from_"].copy())
    found.set("joins", [part.copy() for part in select.args.get("joins") or []])
    return found.where(*(part.copy() for part in kept)) if kept else found


def with_read(query: exp.Select, select: exp.Select) -> str:
    """`query`, over the rows of `select`, with the WITH queries that may read, as SQL."""
    if (written := _read_with(select)) is not None:
        query.set("with_", written)
    return cast(str, query.sql(dialect="trino"))


def _read_with(select: exp.Select) -> exp.With | None:
    """The WITH queries a select may read: those written around it, the outermost first."""
    found: list[exp.Expr] = []
    recursive = False
    at: exp.Expr | None = select
    while at is not None:
        if (written := at.args.get("with_")) is not None:
            found = [*(one.copy() for one in written.expressions), *found]
            recursive = recursive or bool(written.args.get("recursive"))
        at = at.parent
    return exp.With(expressions=found, recursive=recursive) if found else None
