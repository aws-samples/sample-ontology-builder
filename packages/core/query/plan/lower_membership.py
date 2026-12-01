"""Current membership as distinct canonical pairs, with unclassified facts retained."""

from collections.abc import Callable

from sqlglot import exp

from core.query.plan.bound import BoundJoin
from core.query.plan.lower_rows import _Query
from core.query.plan.lower_values import typed
from core.query.plan.nodes import MembershipRows, Plan, Scan, walk
from core.sqltree import aliased, all_of, subquery
from core.sqltree import column as col

FACT = "__membership_fact"
CATEGORY = "__membership_category"
NAME = "__membership_name"

Rows = Callable[[_Query, Plan], exp.Expr]


def _on(join: BoundJoin, child: str, parent: str, source: str, role: str) -> exp.Expr:
    conditions: list[exp.Expr] = [
        exp.EQ(this=col(child, left), expression=col(parent, right)) for left, right in join.pairs
    ]
    conditions += [
        exp.EQ(this=col(parent, name), expression=typed(kind, value))
        for name, value, kind in join.parent_conditions
    ]
    found = all_of(conditions)
    assert found is not None
    found.meta["membership_edge"] = (source, role, join.id, child, parent)
    return found


def membership_rows(q: _Query, node: MembershipRows, read_rows: Rows) -> exp.Expr:
    b = node.binding
    joins = (*b.entity.via, b.entity_join, b.category_join)
    needed: dict[str, set[str]] = {}
    for join in joins:
        needed.setdefault(join.child, set()).update(left for left, _ in join.pairs)
        needed.setdefault(join.parent.id, set()).update(right for _, right in join.pairs)
        needed[join.parent.id].update(name for name, _, _ in join.parent_conditions)
    needed.setdefault(b.fact.table.id, set()).add(b.fact.name)
    needed.setdefault(b.entity.table.id, set()).add(b.entity.name)
    needed.setdefault(b.category.table.id, set()).add(b.category.name)
    if b.category_name is not None:
        needed[b.category.table.id].add(b.category_name.name)

    def projected(rows: Plan, columns: set[str]) -> exp.Select:
        own = _Query(q.names, drop_hidden=q.drop_hidden)
        source = read_rows(own, rows)
        q.reads |= own.reads
        query = exp.select(*(aliased(col(own.base, name), name) for name in sorted(columns))).from_(
            source
        )
        for join in own.joins:
            query = query.join(join)
        kept = all_of(own.where)
        return query.where(kept) if kept is not None else query

    views = {}
    for rows in node.lookups:
        [scan] = [n for n in walk(rows) if isinstance(n, Scan)]
        views[scan.table.id] = projected(rows, needed[scan.table.id])

    # M contains only valid canonical pairs. Invalid and excluded references cannot
    # create an extra NULL membership beside a valid one.
    bridge, entity, category = q.names("b"), q.names("e"), q.names("c")
    member = exp.select(
        aliased(col(entity, b.entity.name), "e"),
        aliased(col(category, b.category.name), "c"),
        *([aliased(col(category, b.category_name.name), "n")] if b.category_name else []),
    ).from_(subquery(views[b.bridge.id].copy(), bridge))
    member = (
        member.join(
            subquery(views[b.entity.table.id].copy(), entity),
            on=_on(b.entity_join, bridge, entity, b.source, "entity"),
            join_type="INNER",
        )
        .join(
            subquery(views[b.category.table.id].copy(), category),
            on=_on(b.category_join, bridge, category, b.source, "category"),
            join_type="INNER",
        )
        .where(
            exp.not_(exp.Is(this=col(entity, b.entity.name), expression=exp.Null())),
            exp.not_(exp.Is(this=col(category, b.category.name), expression=exp.Null())),
        )
        .distinct()
    )
    member.meta["membership_pairs"] = b.source

    # P is fully filtered before classification. Independent, filtered parent
    # lookups are LEFT joins: losing q(f) must not remove an otherwise retained f.
    # Over kept categories, a fact in none of them is not asked of: the attachment is
    # INNER (no unclassified group).
    own, found = q.names("p"), q.names("m")
    population = projected(node.input, needed[b.fact.table.id])
    result = exp.select().from_(subquery(population, own))
    current = own
    for index, join in enumerate(b.entity.via):
        parent = q.names("e")
        result = result.join(
            subquery(views[join.parent.id].copy(), parent),
            on=_on(join, current, parent, b.source, f"path:{index}"),
            join_type="LEFT",
        )
        current = parent
    result = (
        result.join(
            subquery(member, found),
            on=exp.EQ(this=col(current, b.entity.name), expression=col(found, "e")),
            join_type="INNER" if b.categories else "LEFT",
        )
        .select(
            aliased(col(own, b.fact.name), FACT),
            aliased(col(found, "c"), CATEGORY),
            *([aliased(col(found, "n"), NAME)] if b.category_name else []),
        )
        .where(exp.not_(exp.Is(this=col(own, b.fact.name), expression=exp.Null())))
        .distinct()
    )
    result.meta["membership_rows"] = b.source
    result.args["joins"][-1].meta["membership_attachment"] = b.source
    q.base = q.names("membership")
    q.aliases[()] = q.base
    q.projected[b.fact] = FACT
    q.projected[b.category] = CATEGORY
    if b.category_name is not None:
        q.projected[b.category_name] = NAME
    return subquery(result, q.base)
