"""Membership provenance comes from the bound plan and is gated by visible SQL reads."""

from core.query.plan import PlanCompiled
from core.query.plan.bound import BoundColumn, BoundJoin, BoundRule, BoundTable, OwnRule, ParentRule
from core.query.plan.errors import PlanBug
from core.query.plan.nodes import Filter, JoinN1, walk
from core.query.read import (
    Read,
    ReadJoin,
    ReadMembership,
    ReadMembershipColumn,
    ReadMembershipJoin,
    ReadTable,
)


def table(value: BoundTable) -> ReadTable:
    return ReadTable(id=value.id, label=value.label or value.name)


def column(value: BoundColumn) -> ReadMembershipColumn:
    return ReadMembershipColumn(table=value.table.id, column=value.name)


def relation(value: BoundJoin, tables: dict[str, BoundTable]) -> ReadMembershipJoin:
    return ReadMembershipJoin(
        id=value.id,
        child=table(tables[value.child]),
        parent=table(value.parent),
        pairs=list(value.pairs),
        parent_conditions=[(name, literal) for name, literal, _kind in value.parent_conditions],
    )


def from_plan(compiled: PlanCompiled) -> tuple[ReadMembership | None, tuple[ReadJoin, ...]]:
    bound = compiled.bound
    if bound is None or bound.membership is None or compiled.plan is None:
        return None, ()
    membership = bound.membership
    edges = (*membership.entity.via, membership.entity_join, membership.category_join)
    tables = {
        t.id: t
        for t in (
            membership.fact.table,
            membership.bridge,
            membership.entity.table,
            membership.category.table,
            *(edge.parent for edge in edges),
        )
    }
    made = ReadMembership(
        version=membership.version,
        fact=column(membership.fact),
        entity=column(membership.entity),
        category=column(membership.category),
        category_name=column(membership.category_name) if membership.category_name else None,
        bridge=table(membership.bridge),
        fact_path=[relation(edge, tables) for edge in membership.entity.via],
        entity_join=relation(membership.entity_join, tables),
        category_join=relation(membership.category_join, tables),
        time_basis=membership.time_basis,
        null_policy=membership.null_policy,
    )
    selected = {edge.id: edge for edge in edges}

    def rules(rule: BoundRule) -> None:
        if isinstance(rule, ParentRule) and not rule.hidden:
            selected[rule.join.id] = rule.join
            for child in rule.rules:
                rules(child)

    for node in walk(compiled.plan):
        if isinstance(node, JoinN1):
            selected.update((join.id, join) for join in node.via)
        elif (
            isinstance(node, Filter)
            and node.scope == "rule"
            and not node.hidden
            and isinstance(node.predicate, OwnRule | ParentRule)
        ):
            rules(node.predicate)
    joins = tuple(
        ReadJoin(
            child=f"{edge.child}.{left}",
            parent=f"{edge.parent.id}.{right}",
            join=edge.id,
        )
        for edge in selected.values()
        for left, right in edge.pairs
    )
    return made, joins


def attach(
    read: Read | None, membership: ReadMembership | None, joins: tuple[ReadJoin, ...]
) -> Read | None:
    if membership is None:
        return read
    if read is None:
        raise PlanBug("bug.reads", plan="membership", sql="unread")
    visible = {table.id for table in read.tables}
    required = {
        membership.fact.table,
        membership.entity.table,
        membership.category.table,
        membership.bridge.id,
        *(edge.child.id for edge in membership.fact_path),
        *(edge.parent.id for edge in membership.fact_path),
    }
    if not required <= visible:
        raise PlanBug("bug.reads", plan=sorted(required), sql=sorted(visible))
    from core.knowledge.identifiers import column_parts

    return read.model_copy(
        update={
            "membership": membership,
            "population": None,
            "joins": [
                join
                for join in joins
                if column_parts(join.child)[0] in visible
                and column_parts(join.parent)[0] in visible
            ],
        }
    )
