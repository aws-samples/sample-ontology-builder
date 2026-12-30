"""Where a bound spec's rows come from: the tables a question names, the chain of joins
each is reached by, the rules those tables carry (§2.3) and the question's conditions on
them (query-compiler.md, part of resolve).

Joins follow a unique shortest chain. Coverage measures missing parents, not the meaning
of a relationship: two paths are ambiguous even when their coverage differs. Paths the
analysis read to reach one row from every row are one (same_rows.py), and said to be. What
the knowledge does not bind to one thing is a coded ResolveError, never a guess.
"""

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date

from core.knowledge.days import earliest_day, newest_day
from core.knowledge.join_scope import days_checked, holds_on_newest
from core.knowledge.json_columns import list_named
from core.knowledge.labels import a_name
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    RowIdentity,
    TableKnowledge,
)
from core.knowledge.row_identity import row_identity_of, withheld
from core.knowledge.scope_coverage import scope_key
from core.knowledge.sql import (
    Inherited,
    JoinDayMismatch,
    aligned_days,
    date_form,
    entity_rules,
    row_rules,
)
from core.query.default_filter import default_filters, placed_refs
from core.query.join_contract import VERSION as JOIN_CONTRACT
from core.query.join_contract import comparison_supported
from core.query.join_contract import signature as join_signature
from core.query.plan.bound import (
    BoundCodeSet,
    BoundColumn,
    BoundJoin,
    BoundPredicate,
    BoundRule,
    BoundTable,
    DateForm,
    JoinEvidence,
    OneOf,
    OwnRule,
    ParentRule,
    followed_for,
)
from core.query.plan.errors import ResolveError, Unsupported
from core.query.plan.moments import asked
from core.query.plan.same_rows import Chain, standing_for, together, told_of
from core.query.spec import (
    Condition,
    QuerySpec,
)
from core.query.stored_values import EXACT, stored

# The fields a QuerySpec carries about its answer, not what it computes: no plan node
# consumes them (I1 leaves them out).
# The default filters' terms (QuerySpec.defaulted) are words too: their conditions are
# the spec's own, consumed as any (definition table scope.default_filter).
ANSWER_FIELDS = frozenset(
    {
        "answerable",
        "reason",
        # What the reason's words claim, held to the SQL and the rows (query/said.py).
        "said",
        "chat",
        "unsupported",
        # Why the spec refused (data missing, or a shape no field says): read before the plan.
        "refused_for",
        # What a refusal for want of data names missing: looked up before the plan.
        "lacks",
        "used_terms",
        "excluded_terms",
        "assumed_terms",
        "clarify",
        "defaulted",
        # The documents' rules whose conditions are the spec's own (query/repeated_rows.py).
        "counted_once",
        # Who the question says asks (query/scope_choice.py): no condition of its rows.
        "asked_as",
        # What the question says of whole kinds (query/stated_scopes.py): read before the
        # plan (the default filter, the service), never a condition of its own.
        "scopes",
        # The words bounding what is counted, as the question says them: checked against
        # the spec before the plan (relative_days, condition_coverage, age_reference).
        "stated",
        # The words narrowing its rows and what keeps them: held to the spec's conditions
        # before the plan (restricting_words), never a condition of their own.
        "restricting",
        # What the question asks the answer to show: its result is held to it after the
        # plan ran (asked_outputs, answer._spec_unshown), never a part of the query.
        "outputs",
        # What a document says of the figure that the spec does not hold: another path is
        # asked before the plan (answer._spec_path), never a part of the query.
        "rules_unheld",
    }
)

# A figure's own concepts a person defined (Measure.used_terms, Measure.excluded_terms):
# words the code applied before the plan (query/defined_concepts.py), as the question's;
# the places of the numbers the question compared it with (Measure.stated, places in
# QuerySpec.stated), read before the plan (query/metric_choice.threshold_choice); the held
# definition the code expanded it from (Measure.held, Measure.narrowed): what it computes is
# its own fields'.
MEASURE_ANSWER_FIELDS = frozenset({"used_terms", "excluded_terms", "stated", "held", "narrowed"})

# The whole question a part of a drill-across is of, and the tables its figures count.
Reading = tuple[QuerySpec, frozenset[str]]

# Bound the choices for a relationship while retaining enough to select explicitly.
_MOST_CHAINS = 64

_NUMERIC = re.compile(r"^(tinyint|smallint|int|integer|bigint|float|real|double|decimal)")

_VALUE_LISTS = frozenset({"=", "!=", "in", "not in", "between"})

_ONE_VALUE = frozenset({">", ">=", "<", "<=", "like", "not like"})

_EMPTY_LIST = frozenset({"=", "!=", "in", "not in"})


def bound_table(table: TableKnowledge) -> BoundTable:
    """The table as the plan names it: a label that is no name (a description written as
    its label, a sentence) is none, so a note names the table by its name (labels.a_name;
    else a note reads "<a table's whole description>에 행이 없는 플레이어만 셌습니다")."""
    return BoundTable(
        id=table.id,
        database=table.database,
        name=table.name,
        role=table.role,
        label=table.label if a_name(table.label) else "",
        partition_keys=tuple(table.temporal_partition_keys),
        latest=tuple(table.latest_partition.items()),
        newest=newest_day(table),
        knowledge=table,
        earliest=earliest_day(table),
    )


def _is_time(column: ColumnKnowledge) -> bool:
    return column.role == "time" or column.type.lower().startswith(("date", "timestamp"))


def _form(table: TableKnowledge, column: ColumnKnowledge) -> DateForm | None:
    """How a text date writes days (knowledge/sql.py date_form, one measurement)."""
    return date_form(table, column)  # type: ignore[return-value]


def _nullable(table: TableKnowledge, column: ColumnKnowledge) -> bool:
    """Rows may hold no value: any column but a dated partition or a verified key's.
    (The knowledge measures no NULL share yet: unknown is nullable.)"""
    if column.partition_key or column.name in table.temporal_partition_keys:
        return False
    return not (table.key_verified and column.name in table.key_columns)


def bound_column(
    table: TableKnowledge,
    name: str,
    via: tuple[BoundJoin, ...] = (),
    known: ColumnKnowledge | None = None,
    *,
    via_selected: bool = False,
) -> BoundColumn:
    column = known or next((c for c in table.columns if c.name == name), None)
    if column is None and list_named(table, name):
        # A JSON field holding a list: its values as rows are another operation.
        raise Unsupported("json.list_rows", column=f"{table.id}.{name}")
    if column is None:
        raise ResolveError("column.unknown", table=table.id, column=name)
    return BoundColumn(
        table=via[-1].parent if via else bound_table(table),
        name=column.name,
        type=column.type,
        label=column.label or column.name,
        form=_form(table, column),
        nullable=_nullable(table, column),
        partition_key=column.partition_key or column.name in table.temporal_partition_keys,
        via=via,
        via_selected=via_selected,
    )


def other_identifier(column: BoundColumn) -> RowIdentity | None:
    """What says who a row is where `column` holds a placeholder (definition table id.per_group),
    or None. Kept from the person asking, it leaves them no count and no breakdown by `column`."""
    known = column.table.knowledge
    if withheld(known, column.name):
        raise ResolveError(
            "identity.unsaid", table_label=known.label or known.id, column_label=column.label
        )
    return row_identity_of(known, column.name)


def _bound_join(
    snapshot: KnowledgeSnapshot,
    join: JoinKnowledge,
    beaten: Iterable[str] = (),
    parent: TableKnowledge | None = None,
    child: TableKnowledge | None = None,
) -> BoundJoin:
    parent_table = parent or snapshot.table(join.parent_table)
    child_table = child or snapshot.table(join.child_table)
    verification = join.verification
    checked = None
    if verification is not None:
        child_types = {c.name: c.type for c in child_table.columns}
        parent_types = {c.name: c.type for c in parent_table.columns}
        if (
            verification.contract != JOIN_CONTRACT
            or verification.project_id != snapshot.project_id
            or verification.source_id != parent_table.source_id
            or verification.source_id != child_table.source_id
            or verification.signature != join_signature(join.pairs, join.parent_conditions)
            or not verification.parent_complete
            or any(
                not comparison_supported(child_types.get(c, ""), parent_types.get(p, ""))
                for c, p in join.pairs
            )
            or any(child_types.get(c) != kind for c, kind in verification.child_types.items())
            or any(parent_types.get(c) != kind for c, kind in verification.parent_types.items())
            or (not join.aligned_on and not holds_on_newest(join, parent_table))
        ):
            raise ResolveError("join.unverified_scope", join=join.id)
        if join.aligned_on and (checked := days_checked(join, parent_table)) is None:
            raise ResolveError("join.unverified_scope", join=join.id)
    types = {c.name: c.type for c in parent_table.columns}
    parent_day = None
    if join.aligned_on:
        # Two days not written alike meet no row: refused with a code, never unjoined.
        try:
            if child_table is None:
                raise JoinDayMismatch(join, None, None)
            aligned_days(join, child_table, parent_table)
        except JoinDayMismatch as error:
            raise ResolveError(
                "join.day_form", join=join.id, child=error.child or "?", parent=error.parent or "?"
            ) from error
        day = next((c for c in parent_table.columns if c.name == join.aligned_on[1]), None)
        read = bound_column(parent_table, day.name, known=day) if day else None
        # Read as a day: a DATE, a TIMESTAMP or a text date of a known form.
        parent_day = read if read is not None and (not read.text or read.form) else None
    return BoundJoin(
        id=join.id,
        child=join.child_table,
        parent=bound_table(parent_table),
        pairs=tuple((child, parent_column) for child, parent_column in join.pairs),
        parent_conditions=tuple((c, v, types.get(c, "string")) for c, v in join.parent_conditions),
        aligned_on=(join.aligned_on[0], join.aligned_on[1]) if join.aligned_on else None,
        evidence=JoinEvidence(
            cardinality=join.cardinality,
            coverage=join.coverage,
            parent_unique=join.parent_unique,
            inner_safe=join.inner_safe,
            parent_repeats=join.parent_repeats,
            beaten=tuple(beaten),
        ),
        parent_day=parent_day,
        verified_days=(checked.first, checked.last) if checked else None,
        verified_until=checked.until if checked else None,
    )


def _followed(join: JoinKnowledge) -> bool:
    """An N:1 join whose parent was not measured to repeat its key, or repeats it as a
    near-unique parent does (parent_repeats: followed, and said, join.parent_repeats)."""
    return join.cardinality in ("N:1", "1:1") and (
        join.parent_unique is not False or join.parent_repeats > 0
    )


def _of_many(snapshot: KnowledgeSnapshot) -> frozenset[str]:
    """The joins that lead to one row of many: under a condition, to a table whose every row
    belongs to one of theirs by the same columns (the join the other way, on no condition). A
    driver's one express trip is one of the driver's trips, and what is asked of the trips of a
    driver is asked of them all: no path takes such a join unless it is named (definition table
    path.of_many)."""
    belong = {
        (j.child_table, j.parent_table, frozenset(j.pairs))
        for j in snapshot.joins
        if _followed(j) and not j.parent_conditions
    }
    return frozenset(
        j.id
        for j in snapshot.joins
        if j.parent_conditions
        and (j.parent_table, j.child_table, frozenset((p, c) for c, p in j.pairs)) in belong
    )


def _chain_text(start: str, chain: list[JoinKnowledge]) -> str:
    return " → ".join(
        [start, *(f"{j.parent_table}({'+'.join(c for c, _ in j.pairs)})" for j in chain)]
    )


def route_text(snapshot: KnowledgeSnapshot, start: str, chain: Sequence[JoinKnowledge]) -> str:
    """A relationship as a person reads it: the tables' and the columns' labels, never ids."""
    hops = [_label(snapshot, start)]
    for join in chain:
        child = next((t for t in snapshot.tables if t.id == join.child_table), None)
        named = {c.name: c.label or c.name for c in child.columns} if child else {}
        columns = ", ".join(named.get(c, c) for c, _ in join.pairs)
        hops.append(f"{_label(snapshot, join.parent_table)}({columns})")
    return " → ".join(hops)


def scope_orphans(
    snapshot: KnowledgeSnapshot,
    defaulted: Iterable[str],
    held_on: frozenset[str] | None = None,
) -> frozenset[str]:
    """The joins whose rows of an applied default filter's scope (the terms in
    `defaulted`, QuerySpec.defaulted) were measured to meet none across the join
    (scope_coverage 0). `held_on`: the tables the spec holds the default's condition on;
    a refer's key counts only when its table is one, the side its coverage was measured
    for (else a part holding its own share was refused for the other side's share, which
    another part holds apart, measured to meet nothing). None: every
    refer's (SQL a path wrote, whose conditions are not the spec's)."""
    applied = set(defaulted)
    keys = {
        scope_key(ref)
        for term, ref in default_filters(snapshot)
        if term.term in applied and (held_on is None or ref.table in held_on)
    }
    return frozenset(
        j.id for j in snapshot.joins if any(j.scope_coverage.get(k) == 0 for k in keys)
    )


def unmet_joins(snapshot: KnowledgeSnapshot) -> frozenset[str]:
    """The joins none of whose child rows were measured to find a parent (coverage 0):
    whatever is counted along one, nothing is."""
    return frozenset(j.id for j in snapshot.joins if j.coverage == 0)


def dead_joins(snapshot: KnowledgeSnapshot, defaulted: Iterable[str]) -> frozenset[str]:
    """The joins measured to meet none of the rows a question of these applied defaults
    counts: its scope's orphans (scope_orphans) and the joins that meet no row at all."""
    return scope_orphans(snapshot, defaulted) | unmet_joins(snapshot)


def held_on(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> frozenset[str]:
    """The tables `spec` holds a default filter's condition on (placed_refs)."""
    return frozenset(ref.table or "" for _, ref in placed_refs(snapshot, spec))


def with_scope_orphans(
    snapshot: KnowledgeSnapshot,
    defaulted: Iterable[str],
    held: frozenset[str] | None = None,
) -> KnowledgeSnapshot:
    """The snapshot a spec of these applied defaults, held on `held` (held_on; a part's
    own spec for a part), is planned on: its unique paths must reach the scope it holds
    (join_path). Itself when they are the ones it has."""
    orphans = scope_orphans(snapshot, defaulted, held)
    if orphans == snapshot._scope_orphans:
        return snapshot
    scoped = snapshot.model_copy()
    scoped._scope_orphans = orphans
    return scoped


# The refusals of a chain the data does not link (a measured fact, not the spec's
# wording): no other reading of the question, and no other path's SQL, links them.
DATA_UNMET = frozenset({"data.join_unmet", "data.join_unmet_scope"})


def join_path(
    snapshot: KnowledgeSnapshot,
    start: str,
    goal: str,
    *,
    via: Sequence[str] = (),
    parent_conditions: Sequence[tuple[str, str]] | None = None,
) -> tuple[BoundJoin, ...]:
    """A selected N:1 chain, or the unique shortest one, then its measured reach.

    Missing parents cannot choose a relationship's meaning either: a destination join
    does not become the origin join when the origin has no matching data.
    """
    chain = _join_path(snapshot, start, goal, via=via, parent_conditions=parent_conditions)
    dead = snapshot._scope_orphans | unmet_joins(snapshot)
    unmet = [j.id for j in chain if j.id in dead]
    if not unmet:
        return chain
    scoped = any(j in snapshot._scope_orphans for j in unmet)
    raise ResolveError(
        "data.join_unmet_scope" if scoped else "data.join_unmet",
        start=start,
        goal=goal,
        start_label=_label(snapshot, start),
        goal_label=_label(snapshot, goal),
        joins=", ".join(unmet),
    )


def _label(snapshot: KnowledgeSnapshot, table_id: str) -> str:
    found = next((t for t in snapshot.tables if t.id == table_id), None)
    return (found.label or found.id) if found is not None else table_id


def candidate_paths(
    snapshot: KnowledgeSnapshot,
    start: str,
    goal: str,
    *,
    parent_conditions: Sequence[tuple[str, str]] | None = None,
) -> tuple[tuple[str, ...], ...]:
    """The shortest candidate relationships, without choosing one by data coverage: of those
    that reach one row (relationships), the one followed for them."""
    return tuple(
        tuple(join.id for join in standing_for(snapshot, group))
        for group in relationships(snapshot, start, goal, parent_conditions)
    )


def relationships(
    snapshot: KnowledgeSnapshot,
    start: str,
    goal: str,
    parent_conditions: Sequence[tuple[str, str]] | None = None,
) -> list[tuple[Chain, ...]]:
    """The shortest chains of joins between two tables, those the analysis read to reach one
    row from every row together (same_rows.py): a group is one relationship, two are two to
    choose between. Where the chains are as many as are looked for, another may be left out
    that differs: none is told to be another then."""
    found = _candidate_chains(snapshot, start, goal, parent_conditions)
    if len(found) >= _MOST_CHAINS:
        return [(chain,) for chain in found]
    return together(snapshot, found)


def nearest(snapshot: KnowledgeSnapshot) -> dict[str, dict[str, tuple[int, int]]]:
    """Of each table, the tables its joins lead to: how many joins away, and how many chains
    of as few joins go there."""
    outgoing: dict[str, list[str]] = {}
    of_many = _of_many(snapshot)
    for join in snapshot.joins:
        if _followed(join) and join.id not in of_many:
            outgoing.setdefault(join.child_table, []).append(join.parent_table)
    found: dict[str, dict[str, tuple[int, int]]] = {}
    for start in outgoing:
        away: dict[str, tuple[int, int]] = {start: (0, 1)}
        last = [start]
        while last:
            hops = away[last[0]][0] + 1
            reached: dict[str, int] = {}
            for table in last:
                for parent in outgoing.get(table, []):
                    if parent not in away:
                        reached[parent] = reached.get(parent, 0) + away[table][1]
            away |= {parent: (hops, ways) for parent, ways in reached.items()}
            last = list(reached)
        found[start] = {table: to for table, to in away.items() if table != start}
    return found


def _candidate_chains(
    snapshot: KnowledgeSnapshot,
    start: str,
    goal: str,
    parent_conditions: Sequence[tuple[str, str]] | None,
) -> tuple[tuple[JoinKnowledge, ...], ...]:
    if start == goal:
        return ((),) if not parent_conditions else ()
    wanted = tuple(sorted(parent_conditions)) if parent_conditions is not None else None
    outgoing: dict[str, list[JoinKnowledge]] = {}
    of_many = _of_many(snapshot)
    for join in sorted(snapshot.joins, key=lambda value: value.id):
        if _followed(join) and join.id not in of_many:
            if (
                join.parent_table == goal
                and wanted is not None
                and tuple(sorted(join.parent_conditions)) != wanted
            ):
                continue
            outgoing.setdefault(join.child_table, []).append(join)
    distance = {start: 0}
    arriving: dict[str, list[JoinKnowledge]] = {}
    frontier = [start]
    while frontier and goal not in distance:
        reached: list[str] = []
        for table in frontier:
            for join in outgoing.get(table, []):
                parent = join.parent_table
                if parent not in distance:
                    distance[parent] = distance[table] + 1
                    reached.append(parent)
                if distance[parent] == distance[table] + 1:
                    arriving.setdefault(parent, []).append(join)
        frontier = reached
    if goal not in distance:
        return ()

    def chains(table: str) -> list[list[JoinKnowledge]]:
        if table == start:
            return [[]]
        found = []
        for join in arriving.get(table, []):
            for chain in chains(join.child_table):
                found.append([*chain, join])
                if len(found) >= _MOST_CHAINS:
                    return found
        return found

    return tuple(tuple(chain) for chain in chains(goal))


def _join_path(
    snapshot: KnowledgeSnapshot,
    start: str,
    goal: str,
    *,
    via: Sequence[str],
    parent_conditions: Sequence[tuple[str, str]] | None,
) -> tuple[BoundJoin, ...]:
    if via:
        found_by_id = {join.id: join for join in snapshot.joins}
        selected: list[JoinKnowledge] = []
        before: tuple[BoundJoin, ...] = ()
        here = start
        first = found_by_id.get(via[0])
        if first is not None and first.child_table != start:
            # Definition table path.from_elsewhere: named from another table's rows (a definition's,
            # of its own things), it is read after the one relationship the rows have to those.
            groups = relationships(snapshot, start, first.child_table)
            if len(groups) > 1:
                rest = tuple(found_by_id[i] for i in via if i in found_by_id)
                ways = [(*standing_for(snapshot, group), *rest) for group in groups]
                raise _several(snapshot, start, goal, ways)
            if groups:
                before = read_by(snapshot, groups[0], standing_for(snapshot, groups[0]))
                here = first.child_table
        for ident in via:
            join = found_by_id.get(ident)
            if join is None or not _followed(join) or join.child_table != here:
                raise ResolveError(
                    "path.invalid",
                    start=start,
                    goal=goal,
                    start_label=_label(snapshot, start),
                    goal_label=_label(snapshot, goal),
                )
            selected.append(join)
            here = join.parent_table
        if here != goal or (
            parent_conditions is not None
            and tuple(sorted(selected[-1].parent_conditions)) != tuple(sorted(parent_conditions))
        ):
            raise ResolveError(
                "path.invalid",
                start=start,
                goal=goal,
                start_label=_label(snapshot, start),
                goal_label=_label(snapshot, goal),
            )
        return (*before, *(_bound_join(snapshot, join) for join in selected))
    groups = relationships(snapshot, start, goal, parent_conditions)
    if not groups:
        raise ResolveError("path.none", start=start, goal=goal)
    found = [standing_for(snapshot, group) for group in groups]
    if len(found) > 1:
        raise _several(snapshot, start, goal, found)
    return read_by(snapshot, groups[0], found[0])


def _several(
    snapshot: KnowledgeSnapshot, start: str, goal: str, found: Sequence[Chain]
) -> ResolveError:
    """Relationships of two meanings lead there: which is meant is the person's to say."""
    return ResolveError(
        "path.ambiguous",
        start=start,
        goal=goal,
        start_label=_label(snapshot, start),
        goal_label=_label(snapshot, goal),
        chains=", ".join(sorted(_chain_text(start, list(c)) for c in found[:8])),
        routes=", ".join(sorted(route_text(snapshot, start, c) for c in found[:8])),
        hint="",
        via_options=json.dumps([[join.id for join in path] for path in found[:8]]),
    )


def read_by(
    snapshot: KnowledgeSnapshot, group: Sequence[Chain], chain: Chain
) -> tuple[BoundJoin, ...]:
    """`chain` as the plan follows it for a group of relationships that reach one row
    (relationships), said to be followed for them where they are several (OneOf)."""
    joins = tuple(_bound_join(snapshot, j) for j in chain)
    if len(group) == 1:
        return joins
    facts, met = told_of(snapshot, group)
    ways = [joins[:met]]
    for other in group:
        if other is not chain:
            try:
                ways.append(tuple(_bound_join(snapshot, j) for j in other[:met]))
            except ResolveError:
                continue  # one no reference can be read by, however it is named
    compared = bound_table(_table(snapshot, facts[0].table))
    return followed_for(
        joins,
        OneOf(
            ways=tuple(dict.fromkeys(ways)),
            relationship=route_text(snapshot, chain[0].child_table, chain[:met]),
            read_on=min((f.read_on for f in facts if f.read_on), default=None),
            table=compared.label or compared.name,
            rows=facts[0].met if len(facts) == 1 else 0,
        ),
    )


def _table(snapshot: KnowledgeSnapshot, table_id: str) -> TableKnowledge:
    found = next((t for t in snapshot.tables if t.id == table_id), None)
    if found is None:
        raise ResolveError("table.unknown", table=table_id)
    return found


def _reached(
    snapshot: KnowledgeSnapshot,
    counted: str,
    table_id: str,
    column: str,
    *,
    via: Sequence[str] = (),
    field: str = "",
) -> BoundColumn:
    """`table_id`.`column` as read from a row of `counted`."""
    table = _table(snapshot, table_id)
    try:
        path = join_path(snapshot, counted, table_id, via=via)
    except ResolveError as error:
        if field and error.code in {"path.ambiguous", "path.invalid"}:
            raise ResolveError(error.code, **error.params, field=field) from error
        raise
    return bound_column(table, column, path, via_selected=bool(via))


def _typed_check(column: BoundColumn, value: str) -> None:
    kind = column.type.lower()
    try:
        if _NUMERIC.match(kind):
            float(value)
        elif kind.startswith("boolean"):
            if value.lower() not in ("true", "false"):
                raise ValueError(value)
        elif kind.startswith("date"):
            date.fromisoformat(value)
        elif kind.startswith("timestamp"):
            from datetime import datetime

            datetime.fromisoformat(value)
    except ValueError as error:
        raise ResolveError(
            "filter.value_type", value=value, column=column.name, type=column.type
        ) from error


def known_column(column: BoundColumn) -> ColumnKnowledge | None:
    """What the knowledge holds of a bound column (None: a column the view made, a JSON
    field's of no knowledge of its own)."""
    return next((c for c in column.table.knowledge.columns if c.name == column.name), None)


def predicate(column: BoundColumn, op: str, value: str | list[str]) -> BoundPredicate:
    """A condition as §2.3 reads it, its values checked against the column's type (those of a
    column of times as it is asked them: definition table cond.moment) and an exact
    comparison's each read as the column stores it (cond.stored_value: 'Overdue' of a column
    holding 'Overdue   ' is that value)."""
    if op in ("is null", "is not null"):
        return BoundPredicate(column, op, ())
    if isinstance(value, list):
        if op in _EMPTY_LIST and not value:
            raise ResolveError("filter.empty_list", column=column.name, op=op)
        if op not in _VALUE_LISTS:
            raise ResolveError("filter.one_value", column=column.name, op=op)
        values = tuple(value)
    else:
        values = (value,)
    if op == "between" and len(values) != 2:
        raise ResolveError("filter.between", column=column.name)
    if op in _ONE_VALUE and values == ("",):
        raise ResolveError("filter.no_value", column=column.name, op=op)
    if op not in ("like", "not like"):
        values = asked(column, known_column(column), op, values)
        for v in values:
            _typed_check(column, v)
    if op in EXACT:
        values = stored(known_column(column), values)
    return BoundPredicate(column, op, values)


def _condition(
    snapshot: KnowledgeSnapshot, counted: str, c: Condition, *, field: str = ""
) -> BoundPredicate:
    column = _reached(snapshot, counted, c.table, c.column, via=c.via, field=field)
    if c.code_set is not None:
        return _in_code_set(snapshot, counted, column, c)
    return predicate(column, c.op, c.value)


def _in_code_set(
    snapshot: KnowledgeSnapshot, counted: str, column: BoundColumn, c: Condition
) -> BoundPredicate:
    """The column's code in the code set (not in it), a member on the counted row's own
    day (definition table cond.code_set): its dated partition's (a snapshot's day), else its one
    time column's (an event's), else the dictionary's newest."""
    found = next((s for s in snapshot.code_sets if s.id == c.code_set), None)
    if found is None:
        raise ResolveError("filter.code_set_unknown", code_set=c.code_set)
    if c.op not in ("in", "not in") or c.value not in ("", []):
        raise ResolveError("filter.code_set_op", column=column.name, op=c.op)
    if f"{c.table}.{c.column}" not in found.columns:
        raise ResolveError(
            "filter.code_set_column", code_set=found.name, column=f"{c.table}.{c.column}"
        )
    dictionary = _table(snapshot, found.table)
    read = bound_table(dictionary)

    def of(name: str) -> BoundColumn:
        return bound_column(dictionary, name)

    counted_table = _table(snapshot, counted)
    times = [c.name for c in counted_table.columns if c.role == "time"]
    day = next(iter(counted_table.temporal_partition_keys), None) or (
        times[0] if len(times) == 1 else None
    )
    if found.valid is not None and day is None and read.newest is None:
        raise ResolveError("filter.code_set_day", code_set=found.name, table=counted)
    return BoundPredicate(
        column,
        c.op,
        (),
        BoundCodeSet(
            id=found.id,
            dictionary=read,
            code=of(found.code_column),
            key=tuple((of(k), v) for k, v in found.key),
            newest=tuple((of(k), v) for k, v in read.latest),
            rules=table_rules(snapshot, dictionary),
            valid=(of(found.valid[0]), of(found.valid[1])) if found.valid else None,
            day=bound_column(counted_table, day) if day else None,
        ),
    )


def table_rules(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> tuple[BoundRule, ...]:
    """The table's rules as knowledge.sql's entity graph reads them for every path (phase
    1, the Direct catalog, Ontop): its own, and each ancestor entity's it inherits along
    a reference to that entity's key, the hidden ones (firewall.visible) worked out on the
    whole knowledge and applied all the same."""
    rules = row_rules(snapshot, table)
    own = tuple(
        OwnRule(bound_column(table, c.name, known=c), c.excludes_rows_when, hidden=hidden)
        for c, hidden in rules.own
        if c.excludes_rows_when is not None
    )
    return own + _inherited_rules(snapshot, rules.inherited)


@dataclass
class _Reached:
    """A parent the inherited rules read, and what is checked on its rows."""

    join: JoinKnowledge
    parent: TableKnowledge
    hidden: bool
    child: TableKnowledge | None = None
    rules: list[BoundRule] = field(default_factory=list)
    further: dict[tuple[str, bool], _Reached] = field(default_factory=dict)


def _inherited_rules(
    snapshot: KnowledgeSnapshot, inherited: tuple[Inherited, ...]
) -> tuple[ParentRule, ...]:
    """Each ancestor entity's rule (Inherited), its chain's joins nested, and the rules
    whose chains begin alike checked under the same parent rows: each parent is read once
    (a subject's own rule and its owner's, one read of the subject). A chain that goes on
    through a partner of the entity (a group the user of a business record is in) is
    checked under that partner's read, not under a second read of it."""
    roots: dict[tuple[str, bool], _Reached] = {}
    for one in inherited:
        level, reached = roots, None
        for j in one.joins:
            reached = level.setdefault(
                (j.id, one.hidden),
                _Reached(
                    j,
                    one.table(j.parent_table),
                    one.hidden,
                    next((t for t in (*one.read, *snapshot.tables) if t.id == j.child_table), None),
                ),
            )
            level = reached.further
        assert reached is not None
        reached.rules += [r for r in _entity(snapshot, one, one.parent) if r not in reached.rules]

    def rule(reached: _Reached, partner: bool = False) -> ParentRule:
        further = dict(reached.further)
        rules = tuple(
            _with(p, rule(further.pop((p.join.id, p.hidden))))
            if isinstance(p, ParentRule) and p.partner and (p.join.id, p.hidden) in further
            else p
            for p in reached.rules
        )
        return ParentRule(
            _bound_join(snapshot, reached.join, parent=reached.parent, child=reached.child),
            (*rules, *(rule(r) for r in further.values())),
            hidden=reached.hidden,
            partner=partner,
        )

    return tuple(rule(r) for r in roots.values())


def _with(partner: ParentRule, chain: ParentRule) -> ParentRule:
    """A partner's check with what a chain through the same join checks on its rows."""
    more = tuple(r for r in chain.rules if r not in partner.rules)
    return replace(partner, rules=(*partner.rules, *more))


def _entity(
    snapshot: KnowledgeSnapshot, inherited: Inherited, table: TableKnowledge
) -> tuple[BoundRule, ...]:
    """What an ancestor entity checks on `table`'s row: its entity rules where it marks
    rows, and its partners (joined key to key) beside it."""
    hidden = inherited.hidden
    marked = table.id in {t.id for t in inherited.marks}
    flags = tuple(
        OwnRule(bound_column(table, c.name, known=c), c.excludes_rows_when, hidden=hidden)
        for c in (entity_rules(table) if marked else [])
        if c.excludes_rows_when is not None
    )
    partners = tuple(
        ParentRule(
            _bound_join(snapshot, j, parent=inherited.table(j.parent_table), child=table),
            _entity(snapshot, inherited, inherited.table(j.parent_table)),
            hidden=hidden,
            partner=True,
        )
        for j in inherited.partners
        if j.child_table == table.id
    )
    return (*flags, *partners)


def _reaches(snapshot: KnowledgeSnapshot, start: str, goal: str) -> bool:
    try:
        join_path(snapshot, start, goal)
    except ResolveError as error:
        if error.code == "path.none":
            return False
        if error.code in DATA_UNMET:
            return True  # linked in the catalog; refused as unmet where it is followed
        raise
    return True
