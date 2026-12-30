"""Definition table family.combined: a table read with the other members of its family, a family a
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

from dataclasses import fields, is_dataclass, replace
from datetime import date
from typing import TYPE_CHECKING, Any, cast

from sqlglot import exp

from core.knowledge.days import newest_day
from core.knowledge.json_columns import own_columns
from core.knowledge.labels import note_names
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.knowledge.partitions import confirmed, shape
from core.knowledge.sql import row_rules
from core.query.execution_trace import fingerprint
from core.query.notes import note
from core.query.plan.bound import BoundJoin, BoundTable
from core.query.plan.errors import PlanRefusal, ResolveError, Unsupported
from core.query.plan.nodes import Filter, JoinN1, Part, Pin, Plan, RowMarks, Scan, walk
from core.query.plan.resolve_tables import _bound_join, _followed, bound_table
from core.query.spec import QuerySpec, things_asked
from core.sqltree import table as table_ref

if TYPE_CHECKING:
    from core.query.plan.render import Said

# A table read combined -> every member of its family (itself among them), as the
# knowledge holds each, in the family's order.
Members = dict[str, tuple[TableKnowledge, ...]]


def _rule_signature(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> str:
    """Unused joins may differ; implicit row exclusions may not silently disappear."""
    rules = row_rules(snapshot, table)

    def marks(marked: TableKnowledge) -> tuple[object, ...]:
        return (
            marked.role,
            tuple(sorted(marked.key_columns)),
            tuple(
                sorted(
                    (c.name, c.type, c.role, c.excludes_rows_when, c.exclusion_scope)
                    for c in marked.columns
                    if c.excludes_rows_when is not None
                )
            ),
        )

    def joined(join: Any) -> tuple[object, ...]:
        return (
            "$root" if join.child_table == table.id else join.child_table,
            join.parent_table,
            tuple(sorted(join.pairs)),
            tuple(sorted(join.parent_conditions)),
            join.aligned_on,
        )

    return fingerprint(
        [
            sorted(
                (c.name, c.type, c.excludes_rows_when, c.exclusion_scope, hidden)
                for c, hidden in rules.own
            ),
            sorted(
                fingerprint(
                    (
                        inherited.hidden,
                        [joined(join) for join in inherited.joins],
                        sorted(joined(join) for join in inherited.partners),
                        sorted((marked.id, marks(marked)) for marked in inherited.marks),
                    )
                )
                for inherited in rules.inherited
            ),
        ]
    )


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


def _ranged(snapshot: KnowledgeSnapshot, ids: list[str]) -> tuple[dict[str, list[str]], str]:
    """The confirmed family of these members' measured ranges and the column they are on."""
    for family in snapshot.partitioned_families:
        if sorted(family.members) == sorted(ids) and family.ranges and family.ranged_by:
            return family.ranges, family.ranged_by
    return {}, ""


def _period_column(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> str | None:
    """The one time column the spec's period is read on, or None when it is not one (a
    measure reading another, a spec of several periods)."""
    if (
        spec.period is None
        or spec.compare
        or spec.windows
        or spec.during
        or spec.funnel
        or spec.rows_in
        or any(True for _ in things_asked(spec))
        or spec.over is not None
    ):
        return None
    columns = set()
    if spec.period.column is not None:
        columns.add(spec.period.column.column)
    metrics = {m.id: m for m in snapshot.metrics}
    for measure in spec.measures:
        if measure.metric is not None:
            metric = metrics.get(measure.metric)
            if metric is None or metric.time_column is None:
                return None
            columns.add(metric.time_column)
    return next(iter(columns)) if len(columns) == 1 else None


def _overlapping(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, every: tuple[TableKnowledge, ...]
) -> tuple[TableKnowledge, ...]:
    """The members a question's period reads of a table cut by time (time_partitions):
    those whose measured range on the period's column overlaps it, and every one whose
    range is not known; all of them for a question of no period, or of a period on
    another column or another table's (period.parent: the date of the row each belongs to
    bounds no member). Never none: the first member stays, its rows held to the period."""
    ids = [t.id for t in every]
    ranges, column = _ranged(snapshot, ids)
    if not ranges or spec.period is None or _period_column(snapshot, spec) != column:
        return every
    if spec.period.column is not None and spec.period.column.table not in ids:
        return every
    start, end = spec.period.start.isoformat(), spec.period.end.isoformat()
    kept = tuple(
        t
        for t in every
        if t.id not in ranges or (ranges[t.id][0] <= end and start <= ranges[t.id][1])
    )
    return kept or every[:1]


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
        if len({_rule_signature(snapshot, table) for table in every}) > 1:
            raise Unsupported("plan.unplanned", field="combined")
        members[table_id] = _overlapping(snapshot, spec, every)
    if not members:
        return snapshot, members
    tables = [_cover(t, members[t.id]) if t.id in members else t for t in snapshot.tables]
    # Which relationships reach one row was read of each member's own rows: what was read of
    # one is not said of the rest (same_rows.py), and is asked of them together.
    same_rows = [f for f in snapshot.same_rows if f.table not in members]
    return snapshot.model_copy(update={"tables": tables, "same_rows": same_rows}), members


def _rebuilt(
    node: Any, scanned: dict[str, tuple[Any, ...]], unread: frozenset[str] = frozenset()
) -> Any:
    """`node` with each scan of a combined table reading its members too (and not itself,
    the table one of `unread`: no row of it in the question's period)."""
    if isinstance(node, Scan) and node.table.id in scanned:
        return replace(
            node,
            members=scanned[node.table.id],
            source=node.source | {"combined"},
            self_read=node.table.id not in unread,
        )
    if not isinstance(node, Part):
        return node
    changed: dict[str, Any] = {}
    for f in fields(node):
        value = getattr(node, f.name)
        if isinstance(value, Part):
            changed[f.name] = _rebuilt(value, scanned, unread)
        elif isinstance(value, tuple) and any(isinstance(v, Part) for v in value):
            changed[f.name] = tuple(_rebuilt(v, scanned, unread) for v in value)
    return replace(node, **changed) if changed else node


def _reads_one_day(nodes: list[Part], table: BoundTable) -> bool:
    """Whether the plan reads the table on one of its days: its newest partition pinned, or
    a snapshot (its newest day, or the last day of each bucket: the newest member's last
    day is no day of a member whose data ends before it)."""
    return table.day_key is not None or any(
        isinstance(n, Filter) and isinstance(n.predicate, Pin) and n.predicate.table == table
        for n in nodes
    )


def with_members(plan: Plan, members: Members, snapshot: KnowledgeSnapshot | None = None) -> Plan:
    """The plan whose scans of each combined table read its members too. Not planned: a
    plan with no scan of it (its rows read otherwise), one reading a member as a join's
    parent or by itself. Refused: the newest partition read of members whose newest
    partitions differ (family.newest_differs)."""
    scanned = {t: tuple(bound_table(m) for m in every if m.id != t) for t, every in members.items()}
    unread = frozenset(t for t, every in members.items() if t not in {m.id for m in every})
    built: Plan = _rebuilt(plan, scanned, unread)
    nodes = list(walk(built))
    scans = {n.table.id for n in nodes if isinstance(n, Scan)}
    others = {m.id for every in members.values() for m in every} - set(members)
    parents = {j.parent.id for n in nodes if isinstance(n, JoinN1) for j in n.via}
    if not set(members) <= scans or (scans | parents) & others or parents & set(members):
        raise Unsupported("plan.unplanned", field="combined")
    if any(isinstance(n, RowMarks) or (isinstance(n, JoinN1) and n.picks) for n in nodes):
        # Which row of a thing is kept would be told among one member's rows, or every one's.
        raise Unsupported("plan.unplanned", field="combined")
    for scan in (n for n in nodes if isinstance(n, Scan) and n.members):
        every = members[scan.table.id]
        newest = {tuple(sorted(t.latest_partition.items())) for t in every}
        if len(newest) > 1 and _reads_one_day(nodes, scan.table):
            table_id = scan.table.id
            others_said = ", ".join(t.id for t in every if t.id != table_id)
            raise Unsupported("family.newest_differs", table=table_id, others=others_said)
    return _paired(built, snapshot) if snapshot is not None else built


def _used_joins(value: Any) -> dict[str, BoundJoin]:
    if isinstance(value, BoundJoin):
        return {value.id: value}
    if isinstance(value, BoundTable):
        return {}
    if is_dataclass(value) and not isinstance(value, type):
        return {
            key: join
            for f in fields(value)
            for key, join in _used_joins(getattr(value, f.name)).items()
        }
    if isinstance(value, tuple):
        return {key: join for item in value for key, join in _used_joins(item).items()}
    return {}


def _paired(plan: Plan, snapshot: KnowledgeSnapshot) -> Plan:
    """Private row policies use their execution descriptors, never the public catalog."""
    rules = [
        row_rules(snapshot, table.knowledge)
        for node in walk(plan)
        if isinstance(node, Scan) and node.members
        for table in (node.table, *node.members)
    ]
    if not any(rule.hidden for rule in rules):
        return _paired_known(plan, snapshot)
    tables = {table.id: table for table in snapshot.tables}
    joins = {join.id: join for join in snapshot.joins}
    for rule in rules:
        for inherited in rule.inherited:
            for table in (*inherited.read, *inherited.marks, inherited.parent):
                tables[table.id] = table
            for join in (*inherited.joins, *inherited.partners):
                joins[join.id] = join
    execution = snapshot.model_copy(
        update={"tables": list(tables.values()), "joins": list(joins.values())}
    )
    try:
        return _paired_known(plan, execution)
    except PlanRefusal:
        # Even a refusal's table or join name can disclose the rule's private source.
        raise Unsupported("plan.unplanned", field="combined") from None


def _paired_known(plan: Plan, snapshot: KnowledgeSnapshot) -> Plan:
    """Check only joins read by this plan; map regional parents from approved families."""
    families = confirmed(snapshot)
    used = _used_joins(plan)
    direct = {join.id for node in walk(plan) if isinstance(node, JoinN1) for join in node.via}
    paired: dict[str, tuple[tuple[BoundTable, tuple[BoundTable, ...]], ...]] = {}
    until: dict[str, dict[str, date]] = {}
    for scan in (node for node in walk(plan) if isinstance(node, Scan) and node.members):
        parents: dict[str, tuple[BoundTable, list[BoundTable]]] = {}
        holds = until.setdefault(scan.table.id, {})
        for member in scan.members:
            mapped = {scan.table.id: member.id}
            pending = dict(used)
            while pending:
                ready = [join for join in pending.values() if join.child in mapped]
                if not ready:
                    break
                for original in ready:
                    del pending[original.id]
                    candidates = [
                        join
                        for join in snapshot.joins
                        if join.child_table == mapped[original.child]
                        and join.parent_table
                        in families.get(original.parent.id, (original.parent.id,))
                        and sorted(join.pairs) == sorted(original.pairs)
                        and sorted(join.parent_conditions)
                        == sorted((c, v) for c, v, _ in original.parent_conditions)
                        and join.aligned_on == original.aligned_on
                        and _followed(join)
                    ]
                    if len(candidates) != 1:
                        raise Unsupported(
                            "family.joins_differ",
                            table=scan.table.id,
                            others=member.id,
                            parent=original.parent.id,
                        )
                    counterpart = _bound_join(snapshot, candidates[0])
                    parent = counterpart.parent
                    if parent.knowledge.source_id != scan.table.knowledge.source_id:
                        raise Unsupported("across.sources", tables=f"{scan.table.id}, {parent.id}")
                    if (
                        shape(parent.knowledge) != shape(original.parent.knowledge)
                        or counterpart.verified_days != original.verified_days
                        or (
                            original.aligned_on is None
                            and dict(parent.latest) != dict(original.parent.latest)
                        )
                    ):
                        raise Unsupported(
                            "family.joins_differ",
                            table=scan.table.id,
                            others=member.id,
                            parent=original.parent.id,
                        )
                    if (last := counterpart.verified_until) is not None:
                        holds[original.id] = min(
                            last, holds.get(original.id, original.verified_until or last)
                        )
                    if parent.id != original.parent.id:
                        if original.id not in direct:
                            raise Unsupported("plan.unplanned", field="combined")
                        # Hidden/transitive row rules need their own branch plan.
                        rules = row_rules(snapshot, parent.knowledge)
                        old_rules = row_rules(snapshot, original.parent.knowledge)
                        if (
                            rules.inherited
                            or old_rules.inherited
                            or rules.hidden
                            or old_rules.hidden
                        ):
                            raise Unsupported("plan.unplanned", field="combined")
                    if original.parent.id in mapped and mapped[original.parent.id] != parent.id:
                        raise Unsupported("plan.unplanned", field="combined")
                    mapped[original.parent.id] = parent.id
            for id, mapped_id in mapped.items():
                if id == scan.table.id:
                    continue
                original_parent = bound_table(snapshot.table(id))
                parents.setdefault(id, (original_parent, []))[1].append(
                    bound_table(snapshot.table(mapped_id))
                )
        paired[scan.table.id] = tuple(
            (original, tuple(others))
            for original, others in parents.values()
            if any(other.id != original.id for other in others)
        )

    def attach(node: Any) -> Any:
        if isinstance(node, Scan):
            return replace(
                node,
                member_parents=paired.get(node.table.id, ()),
                verified_until=tuple(until.get(node.table.id, {}).items()),
            )
        if not isinstance(node, Part):
            return node
        changes = {}
        for f in fields(node):
            value = getattr(node, f.name)
            if isinstance(value, Part):
                changes[f.name] = attach(value)
            elif isinstance(value, tuple) and any(isinstance(item, Part) for item in value):
                changes[f.name] = tuple(attach(item) for item in value)
        return replace(node, **changes) if changes else node

    return cast(Plan, attach(plan))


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


def _union(scan: Scan, kept: list[exp.Expr], marker: str = "") -> exp.Query:
    if not scan.self_read and not scan.member_parents:
        # The members alone (the table holds none of the period), in its columns' order.
        return _union_tables(scan.table, scan.members, kept, marker, read_first=False)
    return _union_tables(scan.table, scan.members, kept, marker)


def _union_tables(
    first: BoundTable,
    members: tuple[BoundTable, ...],
    kept: list[exp.Expr],
    marker: str = "",
    *,
    read_first: bool = True,
) -> exp.Query:
    """Every member's rows, the table's columns in its order (its own: what the question's view
    reads from them it reads of these rows), each branch kept by `kept` (`first` itself not read
    where not `read_first`)."""
    names = own_columns(first.knowledge)
    branches = []
    for index, table in enumerate((first, *members)):
        if index == 0 and not read_first:
            continue
        branch = exp.select(*(exp.column(n, quoted=True) for n in names)).from_(
            table_ref(table.database, table.name)
        )
        if marker:
            branch = branch.select(exp.alias_(exp.Literal.number(index), marker, quoted=True))
        for condition in kept:
            branch = branch.where(condition.copy())
        branches.append(branch)
    query: exp.Query = branches[0]
    for branch in branches[1:]:
        query = exp.union(query, branch, distinct=False)
    return query


def unread_tables(plan: Plan) -> frozenset[str]:
    """The combined tables the SQL reads only the members of (Scan.self_read false), read
    by no other scan of the plan itself."""
    scans = [n for n in walk(plan) if isinstance(n, Scan)]
    unread = {s.table.id for s in scans if s.members and not s.self_read and not s.member_parents}
    read = {s.table.id for s in scans if s.self_read or not s.members or s.member_parents}
    return frozenset(unread - read)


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
        marker = ""
        if scan.member_parents:
            if not isinstance(owner, exp.Select):
                raise Unsupported("plan.unplanned", field="combined")
            names = {
                c.name.casefold()
                for table in (scan.table, *scan.members, *(p for p, _ in scan.member_parents))
                for c in table.knowledge.columns
            }
            marker = "__knoria_member"
            while marker in names:
                marker += "_"
            for parent, counterparts in scan.member_parents:
                joined = [
                    join
                    for join in owner.args.get("joins", [])
                    if isinstance(join.this, exp.Table)
                    and (join.this.db, join.this.name) == (parent.database, parent.name)
                ]
                if not joined or len(counterparts) != len(scan.members):
                    raise Unsupported("plan.unplanned", field="combined")
                for join in joined:
                    parent_alias = join.this.alias_or_name
                    join.set(
                        "this",
                        exp.Subquery(
                            this=_union_tables(parent, counterparts, [], marker),
                            alias=exp.TableAlias(
                                this=exp.to_identifier(parent_alias, quoted=False)
                            ),
                        ),
                    )
                    join.set(
                        "on",
                        exp.and_(
                            join.args.get("on"),
                            exp.EQ(
                                this=exp.column(marker, table=alias, quoted=True),
                                expression=exp.column(marker, table=parent_alias, quoted=True),
                            ),
                        ),
                    )
                    read.update(table.id for table in counterparts)
        kept = (
            _kept_by(owner, alias, set(scan.table.partition_keys))
            if isinstance(owner, exp.Select)
            else []
        )
        found.replace(
            exp.Subquery(
                this=_union(scan, kept, marker),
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
        ids = [*([scan.table.id] if scan.self_read else []), *(m.id for m in scan.members)]
        said.add(scan, note("table.combined", n=len(ids), tables=", ".join(shown[i] for i in ids)))
        days = {i: newest_day(snapshot.table(i)) for i in ids}
        if len(set(days.values())) > 1:
            each = ", ".join(f"{shown[i]} {d.isoformat() if d else '?'}" for i, d in days.items())
            said.add(scan, note("table.combined_days", days=each))
