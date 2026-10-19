"""정의 표 family.combined: a table read with the other members of its family, a family a
person confirmed is one population cut in parts (knowledge/partitions.py).

The spec names one member and asks it combined (QuerySpec.combined, set by
alike_tables.family_choice for a question naming none). Its rows are then every member's
rows together, as one table's (UNION ALL of the same columns), and every figure,
condition, breakdown and rule of the question is of those rows: a sum of the parts' sums,
a count of distinct keys over all of them (the parts hold different people, measured, so
nobody is counted twice), an average over every row.

Read so only where it is one table's rows: the members of one shape (partitions.shape:
the same columns read the same way, the same partitions and identities), in one source,
joined to the same parents by the same keys. The cover of the rows together is the
members' together: from the first day any holds to the newest any holds (the answer says
when their newest days differ); the newest partition of the rows together is one day only
when it is every member's (a question reading the newest of members whose newest differ
is refused, family.newest_differs: the newest of one member is no day of the others').

Planned on the knowledge with the member's cover widened (combined_view), its scans then
read the members too (with_members), lowered as the union in place of the member's table
wherever the SQL reads it (union_sources), and said (combined_notes). A plan reading the
member otherwise (as the parent of a join, a shape with no scan of it) is not planned.
"""

from dataclasses import fields, replace
from typing import TYPE_CHECKING, Any

from sqlglot import exp

from core.knowledge.days import newest_day
from core.knowledge.labels import note_names
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.knowledge.partitions import confirmed, shape
from core.query.notes import note
from core.query.plan.bound import BoundTable
from core.query.plan.errors import ResolveError, Unsupported
from core.query.plan.nodes import Filter, JoinN1, Part, Pin, Plan, Scan, walk
from core.query.plan.resolve_tables import bound_table
from core.query.spec import QuerySpec
from core.sqltree import table as table_ref

if TYPE_CHECKING:
    from core.query.plan.render import Said

# A table read combined -> every member of its family (itself among them), as the
# knowledge holds each, in the family's order.
Members = dict[str, tuple[TableKnowledge, ...]]


def _joins(snapshot: KnowledgeSnapshot, child: str) -> set[tuple[object, ...]]:
    """What a table is joined to, as its rows are: each parent, by which keys and values."""
    return {
        (j.parent_table, tuple(j.pairs), tuple(j.parent_conditions), j.aligned_on)
        for j in snapshot.joins
        if j.child_table == child
    }


def _together(values: list[str | None], pick: Any) -> str | None:
    """`pick` of the members' values when every member holds one; else not known."""
    return pick(values) if all(values) else None


def _cover(table: TableKnowledge, every: tuple[TableKnowledge, ...]) -> TableKnowledge:
    """`table` as the rows of `every` member are: from the first day any holds to the newest
    any holds (each as written: a dated partition's text sorts as its day)."""

    def by(attribute: str, pick: Any) -> dict[str, str]:
        found = {
            k: _together([getattr(t, attribute).get(k) for t in every], pick)
            for k in getattr(table, attribute)
        }
        return {k: v for k, v in found.items() if v is not None}

    return table.model_copy(
        update={
            "latest_partition": by("latest_partition", max),
            "earliest_partition": by("earliest_partition", min),
            "newest_date": _together([t.newest_date for t in every], max),
            "earliest_date": _together([t.earliest_date for t in every], min),
        }
    )


def combined_view(
    snapshot: KnowledgeSnapshot, spec: QuerySpec
) -> tuple[KnowledgeSnapshot, Members]:
    """The knowledge `spec` is planned on, each table it reads combined covering what its
    members' rows together cover, and each such table's members. Refused: a table whose
    family is not confirmed (or no longer the one confirmed), members of different shapes,
    sources or joins; not planned, two members of one family asked combined."""
    families = confirmed(snapshot)
    members: Members = {}
    for table_id in dict.fromkeys(spec.combined):
        ids = families.get(table_id)
        if ids is None:
            raise ResolveError("family.not_partitioned", table=table_id)
        if any(families[t] == ids for t in members):
            raise Unsupported("plan.unplanned", field="combined")
        every = tuple(snapshot.table(i) for i in ids)
        said = {"table": table_id, "others": ", ".join(i for i in ids if i != table_id)}
        if len({shape(t) for t in every}) > 1:
            raise Unsupported("family.columns_differ", **said)
        if len({t.source_id for t in every}) > 1:
            raise Unsupported("across.sources", tables=", ".join(ids))
        mine = _joins(snapshot, table_id)
        for other in ids:
            differ = mine ^ _joins(snapshot, other)
            if differ:
                parent = min(str(j[0]) for j in differ)
                raise Unsupported("family.joins_differ", parent=parent, **said)
        members[table_id] = every
    if not members:
        return snapshot, members
    tables = [_cover(t, members[t.id]) if t.id in members else t for t in snapshot.tables]
    return snapshot.model_copy(update={"tables": tables}), members


def _rebuilt(node: Any, scanned: dict[str, tuple[Any, ...]]) -> Any:
    """`node` with each scan of a combined table reading its members too."""
    if isinstance(node, Scan) and node.table.id in scanned:
        return replace(node, members=scanned[node.table.id], source=node.source | {"combined"})
    if not isinstance(node, Part):
        return node
    changed: dict[str, Any] = {}
    for f in fields(node):
        value = getattr(node, f.name)
        if isinstance(value, Part):
            changed[f.name] = _rebuilt(value, scanned)
        elif isinstance(value, tuple) and any(isinstance(v, Part) for v in value):
            changed[f.name] = tuple(_rebuilt(v, scanned) for v in value)
    return replace(node, **changed) if changed else node


def _reads_one_day(nodes: list[Part], table: BoundTable) -> bool:
    """Whether the plan reads the table on one of its days: its newest partition pinned, or
    a snapshot (its newest day, or the last day of each bucket: the newest member's last
    day is no day of a member whose data ends before it)."""
    return table.day_key is not None or any(
        isinstance(n, Filter) and isinstance(n.predicate, Pin) and n.predicate.table == table
        for n in nodes
    )


def with_members(plan: Plan, members: Members) -> Plan:
    """The plan whose scans of each combined table read its members too. Not planned: a
    plan with no scan of it (its rows read otherwise), one reading a member as a join's
    parent or by itself. Refused: the newest partition read of members whose newest
    partitions differ (family.newest_differs)."""
    scanned = {t: tuple(bound_table(m) for m in every if m.id != t) for t, every in members.items()}
    built: Plan = _rebuilt(plan, scanned)
    nodes = list(walk(built))
    scans = {n.table.id for n in nodes if isinstance(n, Scan)}
    others = {m.id for every in members.values() for m in every} - set(members)
    parents = {j.parent.id for n in nodes if isinstance(n, JoinN1) for j in n.via}
    if not set(members) <= scans or (scans | parents) & others or parents & set(members):
        raise Unsupported("plan.unplanned", field="combined")
    for scan in (n for n in nodes if isinstance(n, Scan) and n.members):
        every = members[scan.table.id]
        newest = {tuple(sorted(t.latest_partition.items())) for t in every}
        if len(newest) > 1 and _reads_one_day(nodes, scan.table):
            table_id = scan.table.id
            others_said = ", ".join(t.id for t in every if t.id != table_id)
            raise Unsupported("family.newest_differs", table=table_id, others=others_said)
    return built


def _kept_by(select: exp.Select, alias: str, keys: set[str]) -> list[exp.Expr]:
    """The conditions of `select` that read only `alias`'s partition keys, unqualified:
    the rows of its FROM are those they keep before the union as after it (each reads a
    row's own values), and an estimate reading the union's branches sees the partitions
    they keep (scan_estimate)."""
    where = select.args.get("where")
    if where is None:
        return []
    found = []
    for part in where.this.flatten() if isinstance(where.this, exp.And) else [where.this]:
        columns = list(part.find_all(exp.Column))
        if columns and all(c.table == alias and c.name in keys for c in columns):
            bare = part.copy()
            for c in bare.find_all(exp.Column):
                c.set("table", None)
            found.append(bare)
    return found


def _union(scan: Scan, kept: list[exp.Expr]) -> exp.Query:
    """Every member's rows, the table's columns in its order, each branch kept by `kept`."""
    names = [c.name for c in scan.table.knowledge.columns]
    branches = []
    for table in (scan.table, *scan.members):
        branch = exp.select(*(exp.column(n, quoted=True) for n in names)).from_(
            table_ref(table.database, table.name)
        )
        for condition in kept:
            branch = branch.where(condition.copy())
        branches.append(branch)
    query: exp.Query = branches[0]
    for branch in branches[1:]:
        query = exp.union(query, branch, distinct=False)
    return query


def union_sources(tree: exp.Expr, plan: Plan) -> frozenset[str]:
    """Each read of a combined table in `tree` (changed in place) as the union of its
    members' rows, under the alias it was read by; the members the unions read beside it.
    The conditions on its partition keys are read in each branch too where it is a FROM's
    table (never a join's side, whose kept rows its NULL rows would change)."""
    scans = {
        (s.table.database, s.table.name): s for s in walk(plan) if isinstance(s, Scan) and s.members
    }
    read: set[str] = set()
    for found in list(tree.find_all(exp.Table)):
        scan = scans.get((found.db, found.name))
        if scan is None:
            continue
        alias = found.alias or found.name
        owner = found.parent.parent if isinstance(found.parent, exp.From) else None
        kept = (
            _kept_by(owner, alias, set(scan.table.partition_keys))
            if isinstance(owner, exp.Select)
            else []
        )
        found.replace(
            exp.Subquery(
                this=_union(scan, kept),
                alias=exp.TableAlias(this=exp.to_identifier(alias, quoted=False)),
            )
        )
        read.update(m.id for m in scan.members)
    return frozenset(read)


def combined_notes(plan: Plan, said: Said, snapshot: KnowledgeSnapshot) -> None:
    """Each table read combined, said once: how many members and which; and where their
    newest days differ, each one's (the rows together are as new as the newest's)."""
    shown = note_names(snapshot)
    told: set[str] = set()
    for scan in (n for n in walk(plan) if isinstance(n, Scan) and n.members):
        said.noted.add(id(scan))
        if scan.table.id in told:
            continue
        told.add(scan.table.id)
        ids = [scan.table.id, *(m.id for m in scan.members)]
        said.add(scan, note("table.combined", n=len(ids), tables=", ".join(shown[i] for i in ids)))
        days = {i: newest_day(snapshot.table(i)) for i in ids}
        if len(set(days.values())) > 1:
            each = ", ".join(f"{shown[i]} {d.isoformat() if d else '?'}" for i, d in days.items())
            said.add(scan, note("table.combined_days", days=each))
