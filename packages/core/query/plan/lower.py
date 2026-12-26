"""lower: LogicalPlan -> one sqlglot tree (query-compiler.md).

One function per node kind, aliases from one Names issuer walked in the plan's order
(the same plan, the same SQL), output positions counted from the Project's outputs, and
every output CAST to the type the Project declares (I14). Predicates follow §2.3 as the
spec interpreter does: the complements (`!=`, `not in`, `not like`) keep NULL rows.

lower() orders and cuts the Project's query (Sort, Limit); point_check() asks whether a
pick's date is held at all. The nodes are lowered in lower_nodes, over lower_values (values
and days), lower_rows (the rows a query reads), lower_figures (what a figure means),
lower_relations (relations of figures) and lower_calendar (calendars and coverage).
"""

from dataclasses import dataclass

from sqlglot import exp

from core.query.plan.combined import union_sources, unread_tables
from core.query.plan.lower_nodes import _rows, ordered_query
from core.query.plan.lower_relations import _Lowering
from core.query.plan.lower_rows import _Query, finish_told_apart
from core.query.plan.lower_values import _moment, as_day
from core.query.plan.nodes import Pick, Plan
from core.sqltree import (
    Names,
    aliased,
    all_of,
    fragment,
    number,
    subquery,
)


def point_check(p: Pick, *, drop_hidden: bool = False) -> exp.Select:
    """Whether the date `p` picks can be picked for anyone: 1 when a row of the other rows
    (their rules and conditions) holds it, else 0. A date of no row leaves every counted
    row without one, so the answer says nothing; asked only then (answer._picked_none),
    reading no more than the pick did."""
    inner = _Query(Names(), drop_hidden=drop_hidden)
    source = _rows(inner, p.other)
    value = (
        _moment(p.column, inner.ref(p.column))
        if p.moment
        else as_day(p.column, inner.ref(p.column))
    )
    one = exp.select(number(1)).from_(source)
    for join in inner.joins:
        one = one.join(join)
    kept = all_of([*inner.where, exp.not_(exp.Is(this=value, expression=exp.Null()))])
    assert kept is not None
    one = one.where(kept).limit(1)
    union_sources(one, p.other)
    return exp.select(aliased(fragment("count(*)"), "n")).from_(subquery(one, inner.names("e")))


@dataclass(frozen=True)
class Lowered:
    tree: exp.Query
    reads: frozenset[str]
    # The Project's own SELECT, before it is ordered and cut: its outputs in order.
    select: exp.Select


def lower(plan: Plan, *, drop_hidden: bool = False) -> Lowered:
    """The plan as one query; `drop_hidden`: without the rules the person may not see
    (what their scope is checked against, I11)."""
    ctx = _Lowering(Names(), drop_hidden)
    query, select, _ = ordered_query(ctx, plan)
    finish_told_apart(query)
    # Definition table family.combined: a table read with its family's other members, their rows
    # together wherever the query reads it. (`select` is read for its outputs alone, I14.)
    combined = union_sources(query, plan)
    return Lowered(query, (frozenset(ctx.reads) - unread_tables(plan)) | combined, select)
