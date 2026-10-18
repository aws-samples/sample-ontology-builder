"""lower: LogicalPlan -> one sqlglot tree (COMPILER-DESIGN.md §2.6).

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

from core.query.plan.combined import union_sources
from core.query.plan.errors import Unsupported
from core.query.plan.lower_nodes import _part, _rows, _shown
from core.query.plan.lower_relations import _Lowering
from core.query.plan.lower_rows import _Query
from core.query.plan.lower_values import _moment, as_day
from core.query.plan.nodes import Limit, Pick, Plan, Project, Sort, is_part
from core.sqltree import (
    Key,
    Names,
    aliased,
    all_of,
    cut_first,
    fragment,
    number,
    string,
    subquery,
)
from core.sqltree import column as col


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
    layers: list[Sort | Limit] = []
    node = plan
    while isinstance(node, Sort | Limit):
        layers.append(node)
        node = node.input
    if not isinstance(node, Project):
        raise Unsupported("plan.unplanned", field=type(node).__name__)
    select = _part(ctx, node).query if is_part(node) else _shown(ctx, node)
    assert isinstance(select, exp.Select)
    query: exp.Query = select
    positions = {o.name: i + 1 for i, o in enumerate(node.outputs)}
    if layers and isinstance(layers[0], Sort) and layers[0].beyond_first:
        shown, limit, cut = layers
        assert isinstance(shown, Sort) and isinstance(limit, Limit) and isinstance(cut, Sort)

        def keys(sort: Sort) -> list[Key]:
            return [(positions[k.output], k.desc, k.nulls_first) for k in sort.keys.keys]

        query = cut_first(select, keys(cut), keys(shown), limit.n, ctx.names)
        layers = []
    for layer in reversed(layers):
        if isinstance(layer, Sort):
            among = any(k.among for k in layer.keys.keys)
            if (
                isinstance(query, exp.Select)
                and not query.args.get("limit")
                and not query.args.get("order")
                and not among
            ):
                target = query
                alias = None
            else:
                alias = ctx.names("s")
                target = exp.select(exp.Star()).from_(
                    exp.Subquery(
                        this=query,
                        alias=exp.TableAlias(this=exp.to_identifier(alias, quoted=False)),
                    )
                )
            query = target.order_by(
                *(
                    exp.Ordered(
                        this=_placed(col(alias, k.output), k.among)
                        if k.among
                        else number(positions[k.output]),
                        desc=k.desc,
                        nulls_first=k.nulls_first,
                    )
                    for k in layer.keys.keys
                )
            )
        else:
            if layer.offset:
                query = query.offset(layer.offset)
            query = query.limit(layer.n)
    # 정의 표 family.combined: a table read with its family's other members, their rows
    # together wherever the query reads it (the Project's own SELECT too, when cut apart).
    combined = union_sources(query, plan)
    if not any(n is select for n in query.walk()):
        combined |= union_sources(select, plan)
    return Lowered(query, frozenset(ctx.reads) | combined, select)


def _placed(value: exp.Expr, among: tuple[str, ...]) -> exp.Expr:
    """A value's place among `among` (NULL for any other)."""
    return exp.Case(
        ifs=[
            exp.If(this=exp.EQ(this=value.copy(), expression=string(v)), true=number(i))
            for i, v in enumerate(among)
        ]
    )
