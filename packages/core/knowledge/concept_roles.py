"""Columns of one role across services: one concept, a binding in each service's table.

Concepts are found table by table: each interpretation names the concepts its own table's
columns point at. A role the same thing plays in several services' tables (an error code
in each service's error log, the result of applying a configuration to a device in each
service) is then bound in one table only, or in none, and a question naming it with no
service is read from whichever table the spec found first, never asked which service.

Bound here from what the analysis already measured or wrote, the same way for any
database, and derived again at every publish:

- the columns: codes, and result statuses (some values marking a success, others a
  failure, as the analysis read them: ColumnKnowledge.outcomes) of a table some service or
  group term holds (service_choice's scope terms); never a structural (_) column, nor
  one naming an instance of a concept (a tenant's id, whatever its role), nor another
  dimension (a model, a city: an attribute of the thing a row is about);
- two columns of one kind (both results, or both not) play one role when a name of one,
  its label or a synonym of two words or more, is a name of the other ("오류 코드" of an
  agent's and of a log's error code); a one-word name ("상태") says only what kind of
  column it is;
- or when both are result statuses (an operation with a success and a failure among
  their values, as the analysis read them) of tables whose rows are of one
  concept: one table's instances are the other's, or what its rows refer to (a device's
  configuration result, a device's policy record's result), never two tables naming one
  owner alone (a tenant every table names);
- a role is kept when its columns lie in two services or more: within one service the
  twins and the family rules see the tables already.

Values of two role bindings may differ (one service's 502 is not another's), so a role
binding is no reference: no instance IRI, no join (Concept.role_bindings). A role one
of whose columns a concept already binds is that concept's; another is a concept of its
own (source ROLE_SOURCE), named by its columns' most common name and labelled by the
name most of its services share.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

from core.knowledge.labels import name_words
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    KnowledgeSnapshot,
    RoleBinding,
    TermKnowledge,
)

# Where a concept of a role only (no table's column names its instances) came from.
ROLE_SOURCE = "roles"

# The column roles whose values a role is (codes, statuses), not ids, measures or times.
VALUE_ROLES = frozenset({"code", "dimension"})

# A name of fewer words says what kind of column it is ("상태", "code"), not which.
NAME_WORDS = 2


def scope_terms(snapshot: KnowledgeSnapshot) -> list[TermKnowledge]:
    """Terms naming a set of tables and nothing in them: a service or group. Not a pick
    the person made in a conversation, nor a family's default (those pick, not group),
    nor a document's definition of a word: one table's rows read as the document says
    (definition_choice.document_terms), which names that table and no column when its
    rule conditions none, and groups nothing; nor a source's definition of its own data
    (describes_tables: "devices", "customerId (tenants)" naming the collections they are
    about, which hold one kind of record in each of several services)."""
    known = {t.id for t in snapshot.tables}
    return [
        t
        for t in snapshot.terms
        if t.refers
        and all(r.table and not r.column and not r.values for r in t.refers)
        and any(r.table in known for r in t.refers)
        and not t.default_scope
        and not t.default_filter
        and not t.describes_tables
        and not t.source.startswith(("conversation:", "document:"))
    ]


@dataclass(frozen=True)
class ServiceGroup:
    """The scope terms that hold tables together (a service and the source's group name
    for it), the tables they hold, and the name an option shows: a person's term before a
    source's grouping, then the one holding the most tables."""

    name: str
    terms: tuple[TermKnowledge, ...]
    tables: frozenset[str]

    @property
    def words(self) -> tuple[str, ...]:
        return tuple(
            dict.fromkeys(w for t in self.terms for w in [t.term, *t.synonyms] if w.strip())
        )


def service_groups(snapshot: KnowledgeSnapshot) -> dict[str, ServiceGroup]:
    """Table id -> the service group holding it: scope terms sharing a table are one."""
    terms = scope_terms(snapshot)
    known = {t.id for t in snapshot.tables}
    parent = list(range(len(terms)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    holders: dict[str, list[int]] = defaultdict(list)
    for i, term in enumerate(terms):
        for ref in term.refers:
            if ref.table in known:
                holders[ref.table].append(i)
    for held in holders.values():
        for other in held[1:]:
            parent[root(other)] = root(held[0])
    members: dict[int, list[int]] = defaultdict(list)
    for i in range(len(terms)):
        members[root(i)].append(i)
    groups: dict[int, ServiceGroup] = {}
    for key, indexes in members.items():
        group = [terms[i] for i in indexes]
        tables = frozenset(r.table for t in group for r in t.refers if r.table in known)

        def rank(i: int) -> tuple[bool, int, int]:
            term = terms[i]
            held = {r.table for r in term.refers if r.table in known}
            return (term.source.startswith("source-context:"), -len(held), i)

        named = terms[min(indexes, key=rank)].term
        groups[key] = ServiceGroup(named, tuple(group), tables)
    return {table: groups[root(held[0])] for table, held in holders.items()}


def roles_as_seen(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """One person's view with the service of each role's column named by the terms the view
    holds, and a role that is a concept of its own called by its columns' names there: found
    at publish on the whole knowledge, they may be ones they are not shown. The role is theirs
    still, its columns are."""
    if not any(c.role_bindings for c in snapshot.concepts):
        return snapshot
    groups = service_groups(snapshot)

    def service(table: str) -> str:
        return groups[table].name if table in groups else ""

    def seen(concept: Concept) -> Concept:
        bindings = [
            b.model_copy(update={"service": service(b.table)}) for b in concept.role_bindings
        ]
        update: dict[str, Any] = {"role_bindings": bindings}
        if concept.source == ROLE_SOURCE:
            label, synonyms = _label(snapshot, [(b.table, b.column) for b in bindings])
            if (label, synonyms) != (concept.label, concept.synonyms):
                update |= {"label": label, "synonyms": synonyms, "i18n": {}, "unknown_forms": {}}
        return concept.model_copy(update=update)

    return snapshot.model_copy(
        update={"concepts": [seen(c) if c.role_bindings else c for c in snapshot.concepts]}
    )


def _names(column: ColumnKnowledge) -> dict[str, int]:
    """The column's names (label, synonyms) as compared: their words run together, with
    how many words each has."""
    found: dict[str, int] = {}
    for written in [column.label, *column.synonyms]:
        words = name_words(written)
        if words:
            key = "".join(words)
            found[key] = max(found.get(key, 0), len(words))
    return found


def marks_outcomes(column: ColumnKnowledge) -> bool:
    """Whether some of the column's values mark a success and others a failure, as the
    analysis read them (ColumnKnowledge.outcomes): a result status, whether or not its
    values' operations are told apart."""
    return any(o.success for o in column.outcomes) and any(o.failure for o in column.outcomes)


def result_values(column: ColumnKnowledge) -> tuple[list[str], list[str]] | None:
    """The success and the failure values of the column's one operation that has both
    (ColumnKnowledge.outcomes); None when no operation has both, or several do (which one
    a figure means is not the column's to say)."""
    both = [o for o in column.outcomes if o.success and o.failure]
    if len(both) != 1:
        return None
    return both[0].success, both[0].failure


def _entities(snapshot: KnowledgeSnapshot) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Table -> the concepts its rows are instances of (its identity), and table -> those
    and the concepts it holds a reference to; a structural (_) key is neither."""
    identity: dict[str, set[str]] = defaultdict(set)
    named: dict[str, set[str]] = defaultdict(set)
    for concept in snapshot.concepts:
        for binding in concept.bindings:
            if binding.aligned and not any(c.startswith("_") for c in binding.columns):
                named[binding.table].add(concept.name)
                if binding.identity:
                    identity[binding.table].add(concept.name)
    return identity, named


def _instance_columns(snapshot: KnowledgeSnapshot) -> set[tuple[str, str]]:
    """The columns naming an instance of a concept some table is the identity of (a
    tenant's id, a device's): identifiers, whatever role the analysis gave them."""
    found = set()
    for concept in snapshot.concepts:
        if not any(b.identity for b in concept.bindings):
            continue
        for binding in concept.bindings:
            if binding.aligned:
                found |= {(binding.table, c) for c in binding.columns}
    return found


def _of_one(a: str, b: str, identity: dict[str, set[str]], named: dict[str, set[str]]) -> bool:
    """Whether the rows of two tables are about one concept: one's instances are the
    other's, or are what the other's rows refer to (a device's, a device's policy
    record's); never two tables merely naming one owner (a tenant every table names)."""
    return bool(
        identity.get(a, set()) & named.get(b, set()) or identity.get(b, set()) & named.get(a, set())
    )


@dataclass(frozen=True)
class _Column:
    table: str
    column: ColumnKnowledge
    service: ServiceGroup
    names: dict[str, int]
    outcomes: bool


def role_groups(snapshot: KnowledgeSnapshot) -> list[list[tuple[str, str]]]:
    """Each role's columns (table id, column), in the tables' and columns' order: those
    tied by a name or as result statuses of one concept's rows (module docstring), lying
    in two service groups or more."""
    services = service_groups(snapshot)
    instances = _instance_columns(snapshot)
    columns: list[_Column] = []
    for table in sorted(snapshot.tables, key=lambda t: t.id):
        if table.id not in services:
            continue
        for column in table.columns:
            if (
                column.role not in VALUE_ROLES
                or column.name.startswith("_")
                or (table.id, column.name) in instances
            ):
                continue
            outcomes = marks_outcomes(column)
            if column.role != "code" and not outcomes:
                continue  # a dimension is an attribute of something, unless a result
            columns.append(_Column(table.id, column, services[table.id], _names(column), outcomes))
    parent = list(range(len(columns)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def tie(a: int, b: int) -> None:
        parent[root(b)] = root(a)

    # A name ties columns of one kind: results with results, codes with codes (a log's
    # kind and a device's state are not one role for sharing "로그 유형").
    by_name: dict[tuple[str, bool], list[int]] = defaultdict(list)
    for i, c in enumerate(columns):
        for key, words in c.names.items():
            if words >= NAME_WORDS:
                by_name[(key, c.outcomes)].append(i)
    for held in by_name.values():
        for other in held[1:]:
            tie(held[0], other)
    identity, named = _entities(snapshot)
    results = [i for i, c in enumerate(columns) if c.outcomes]
    for n, a in enumerate(results):
        for b in results[n + 1 :]:
            if _of_one(columns[a].table, columns[b].table, identity, named):
                tie(a, b)
    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(len(columns)):
        groups[root(i)].append(i)
    return [
        [(columns[i].table, columns[i].column.name) for i in members]
        for members in groups.values()
        if len({columns[i].service.name for i in members}) > 1
    ]


def _label(snapshot: KnowledgeSnapshot, members: list[tuple[str, str]]) -> tuple[str, list[str]]:
    """The name most of the role's services say (as written first), and its other names
    two or more services say."""
    services = service_groups(snapshot)
    # In a person's view the service of a table may be one they are not shown: its own then.
    held = {table: services[table].name if table in services else table for table, _ in members}
    said: dict[str, set[str]] = defaultdict(set)
    written: dict[str, str] = {}
    for table, name in members:
        column = next(c for c in snapshot.table(table).columns if c.name == name)
        for text in [column.label, *column.synonyms]:
            words = name_words(text)
            if len(words) >= NAME_WORDS:
                key = "".join(words)
                said[key].add(held[table])
                written.setdefault(key, text.strip())
    ranked = sorted(said, key=lambda k: (-len(said[k]), list(written).index(k)))
    if not ranked:
        table, name = members[0]
        column = next(c for c in snapshot.table(table).columns if c.name == name)
        return column.label or name, []
    return written[ranked[0]], [written[k] for k in ranked[1:] if len(said[k]) > 1]


def _name(members: list[tuple[str, str]], taken: set[str]) -> str:
    """A role concept's name: its columns' most common name, the shortest of the tied;
    numbered past a concept's name already taken."""
    counts = Counter(name.lower() for _, name in members)
    base = min(counts, key=lambda n: (-counts[n], len(n), n))
    found, n = base, 2
    while found in taken:
        found, n = f"{base}_{n}", n + 1
    return found


def with_roles(snapshot: KnowledgeSnapshot) -> list[Concept]:
    """The snapshot's concepts with their role bindings (module docstring): those of a
    role one of whose columns a concept binds on it, the rest as concepts of their own.
    `snapshot`'s concepts are derived (their bindings settled) and hold no concept of a
    role only."""
    services = service_groups(snapshot)
    concepts = {c.name: c for c in snapshot.concepts}
    bound: dict[tuple[str, str], set[str]] = defaultdict(set)
    for concept in snapshot.concepts:
        for binding in concept.bindings:
            if len(binding.columns) == 1:
                bound[(binding.table, binding.columns[0])].add(concept.name)
    roles: dict[str, list[RoleBinding]] = defaultdict(list)
    added: list[Concept] = []
    for members in role_groups(snapshot):
        holders = Counter(n for m in members for n in bound.get(m, ()))
        bindings = []
        for table, name in members:
            column = next(c for c in snapshot.table(table).columns if c.name == name)
            result = result_values(column)
            bindings.append(
                RoleBinding(
                    table=table,
                    column=name,
                    service=services[table].name,
                    success=result[0] if result else [],
                    failure=result[1] if result else [],
                )
            )
        if holders:
            owner = min(holders, key=lambda n: (-holders[n], n))
            roles[owner].extend(bindings)
            continue
        label, synonyms = _label(snapshot, members)
        name = _name(members, set(concepts) | {c.name for c in added})
        added.append(
            Concept(
                name=name,
                label=label,
                synonyms=synonyms,
                source=ROLE_SOURCE,
                role_bindings=bindings,
            )
        )
    kept = [
        c.model_copy(update={"role_bindings": roles.get(c.name, [])})
        if roles.get(c.name) or c.role_bindings
        else c
        for c in snapshot.concepts
    ]
    return sorted([*kept, *added], key=lambda c: c.name)


def role_of(snapshot: KnowledgeSnapshot, table: str, column: str) -> Concept | None:
    """The concept whose role bindings hold the column, if one does."""
    for concept in snapshot.concepts:
        if any(b.table == table and b.column == column for b in concept.role_bindings):
            return concept
    return None
