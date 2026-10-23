"""Where a bound spec's rows come from: the tables a question names, the chain of joins
each is reached by, the rules those tables carry (§2.3) and the question's conditions on
them (COMPILER-DESIGN.md §2.1, part of resolve).

Joins are followed by evidence: the shortest chain whose weakest join found most of its
parents; two alike are asked about. What the knowledge does not bind to one thing is a
coded ResolveError, never a guess.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date

from core.knowledge.days import day_of, earliest_day, newest_day
from core.knowledge.labels import a_name
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
)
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
    OwnRule,
    ParentRule,
)
from core.query.plan.errors import ResolveError
from core.query.spec import (
    Condition,
    QuerySpec,
)

# The fields a QuerySpec carries about its answer, not what it computes: no plan node
# consumes them (I1 leaves them out).
# The default filters' terms (QuerySpec.defaulted) are words too: their conditions are
# the spec's own, consumed as any (정의 표 scope.default_filter).
ANSWER_FIELDS = frozenset(
    {
        "answerable",
        "reason",
        "chat",
        "unsupported",
        "used_terms",
        "assumed_terms",
        "clarify",
        "defaulted",
        # Who the question says asks (query/scope_choice.py): no condition of its rows.
        "asked_as",
    }
)

# The whole question a part of a drill-across is of, and the tables its figures count.
Reading = tuple[QuerySpec, frozenset[str]]

# Chains of joins looked at, at most, to choose one.
_MOST_CHAINS = 64

_NUMERIC = re.compile(r"^(tinyint|smallint|int|integer|bigint|float|real|double|decimal)")

_VALUE_LISTS = frozenset({"=", "!=", "in", "not in", "between"})

_ONE_VALUE = frozenset({">", ">=", "<", "<=", "like", "not like"})

_EMPTY_LIST = frozenset({"=", "!=", "in", "not in"})


def bound_table(table: TableKnowledge) -> BoundTable:
    """The table as the plan names it: a label that is no name (a description written as
    its label, a sentence) is none, so a note names the table by its name (labels.a_name;
    2026-10-07: notes read "<a table's whole description>에 행이 없는 플레이어만 셌습니다")."""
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
) -> BoundColumn:
    column = known or next((c for c in table.columns if c.name == name), None)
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
    )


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
    verified_days = None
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
            or (
                not join.aligned_on
                and verification.parent_partition != parent_table.latest_partition
            )
        ):
            raise ResolveError("join.unverified_scope", join=join.id)
        if join.aligned_on:
            days = [day_of(value) for value in verification.aligned_days]
            if not days or any(day is None for day in days):
                raise ResolveError("join.unverified_scope", join=join.id)
            known_days = [day for day in days if day is not None]
            verified_days = (min(known_days), max(known_days))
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
        verified_days=verified_days,
    )


def _followed(join: JoinKnowledge) -> bool:
    """An N:1 join whose parent was not measured to repeat its key, or repeats it as a
    near-unique parent does (parent_repeats: followed, and said, join.parent_repeats)."""
    return join.cardinality in ("N:1", "1:1") and (
        join.parent_unique is not False or join.parent_repeats > 0
    )


def _chain_text(start: str, chain: list[JoinKnowledge]) -> str:
    return " → ".join(
        [start, *(f"{j.parent_table}({'+'.join(c for c, _ in j.pairs)})" for j in chain)]
    )


def scope_orphans(
    snapshot: KnowledgeSnapshot,
    defaulted: Iterable[str],
    held_on: frozenset[str] | None = None,
) -> frozenset[str]:
    """The joins whose rows of an applied default filter's scope (the terms in
    `defaulted`, QuerySpec.defaulted) were measured to meet none across the join
    (scope_coverage 0). `held_on`: the tables the spec holds the default's condition on;
    a refer's key counts only when its table is one, the side its coverage was measured
    for (F21, 2026-10-22: a part holding its own share was refused for the other side's
    share, which another part holds apart, measured to meet nothing). None: every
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
    own spec for a part), is planned on: its paths avoid the joins the scope it holds
    never meets (join_path). Itself when they are the ones it has."""
    orphans = scope_orphans(snapshot, defaulted, held)
    if orphans == snapshot._scope_orphans:
        return snapshot
    scoped = snapshot.model_copy()
    scoped._scope_orphans = orphans
    return scoped


# The refusals of a chain the data does not link (a measured fact, not the spec's
# wording): no other reading of the question, and no other path's SQL, links them.
DATA_UNMET = frozenset({"data.join_unmet", "data.join_unmet_scope"})


def join_path(snapshot: KnowledgeSnapshot, start: str, goal: str) -> tuple[BoundJoin, ...]:
    """The chain of N:1 joins from `start` to `goal`: the shortest, and among those the
    one whose weakest join was measured strongest. Two alike: path.ambiguous. A join
    measured to meet none of the rows counted (dead_joins: the question's applied default
    filter never meets it, with_scope_orphans, or no row finds its parent) is left out;
    when every chain passes through one, the data does not link the two tables for this
    question: refused as such (DATA_UNMET), never planned to count nothing."""
    dead = snapshot._scope_orphans | unmet_joins(snapshot)
    if not dead:
        return _join_path(snapshot, start, goal, frozenset())
    try:
        return _join_path(snapshot, start, goal, dead)
    except ResolveError as error:
        if error.code != "path.none":
            raise
    chain = _join_path(snapshot, start, goal, frozenset())
    unmet = [j.id for j in chain if j.id in dead]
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


def _join_path(
    snapshot: KnowledgeSnapshot, start: str, goal: str, skipped: frozenset[str]
) -> tuple[BoundJoin, ...]:
    if start == goal:
        return ()
    outgoing: dict[str, list[JoinKnowledge]] = {}
    for join in snapshot.joins:
        if _followed(join) and join.id not in skipped:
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
        raise ResolveError("path.none", start=start, goal=goal)

    def chains(table: str) -> list[list[JoinKnowledge]]:
        if table == start:
            return [[]]
        found = []
        for join in arriving.get(table, []):
            for chain in chains(join.child_table):
                found.append([*chain, join])
                if len(found) > _MOST_CHAINS:
                    return found
        return found

    def strength(chain: list[JoinKnowledge]) -> float:
        return min((j.coverage or 0.0) for j in chain)

    ranked = sorted(chains(goal), key=strength, reverse=True)
    best = [c for c in ranked if strength(c) == strength(ranked[0])]
    if len(best) > 1:
        raise ResolveError(
            "path.ambiguous",
            start=start,
            goal=goal,
            chains=", ".join(_chain_text(start, c) for c in best[:4]),
            hint="",
        )
    beaten = [_chain_text(start, c) for c in ranked if c is not best[0]]
    return tuple(_bound_join(snapshot, j, beaten if i == 0 else ()) for i, j in enumerate(best[0]))


def _table(snapshot: KnowledgeSnapshot, table_id: str) -> TableKnowledge:
    found = next((t for t in snapshot.tables if t.id == table_id), None)
    if found is None:
        raise ResolveError("table.unknown", table=table_id)
    return found


def _reached(snapshot: KnowledgeSnapshot, counted: str, table_id: str, column: str) -> BoundColumn:
    """`table_id`.`column` as read from a row of `counted`."""
    table = _table(snapshot, table_id)
    return bound_column(table, column, join_path(snapshot, counted, table_id))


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


def predicate(column: BoundColumn, op: str, value: str | list[str]) -> BoundPredicate:
    """A condition as §2.3 reads it, its values checked against the column's type."""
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
        for v in values:
            _typed_check(column, v)
    return BoundPredicate(column, op, values)


def _condition(snapshot: KnowledgeSnapshot, counted: str, c: Condition) -> BoundPredicate:
    column = _reached(snapshot, counted, c.table, c.column)
    if c.code_set is not None:
        return _in_code_set(snapshot, counted, column, c)
    return predicate(column, c.op, c.value)


def _in_code_set(
    snapshot: KnowledgeSnapshot, counted: str, column: BoundColumn, c: Condition
) -> BoundPredicate:
    """The column's code in the code set (not in it), a member on the counted row's own
    day (정의 표 cond.code_set): its dated partition's (a snapshot's day), else its one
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
