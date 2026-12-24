"""Concepts as an ontology: what identifies one, where it appears, how concepts relate.

The analysis names the concepts and says which columns of a table point at one (the
concept's `identifiers`). The rest is derived from what was measured, the same way
for any database:

- identity: the table's rows are the concept's instances, one per row at a time. The
  claimed columns hold the table's key (less its time partitions), or they were
  counted unique in the newest partition (`TableKnowledge.unique_sets`).
- reference: columns holding an instance's key. Either the analysis claimed them, or
  they are the child side of a measured join into a table the concept is the identity
  of, matched column for column. What was measured beats what was stated.
- key: how many columns identify one instance. A binding of another shape cannot name
  the same instance, so it is kept as a problem, not joined up.
- relation: a table the concept is the identity of, holding a reference to another
  concept. Each instance has one (a character's user, a user's first country).

- role: columns of one role across services' tables, bound by role, not by identity
  (concept_roles): no instance IRI, no join.

An instance gets one IRI wherever it appears (`entity/user/{guid}`), so the tables
that name the same user, and later documents and APIs, meet at one node.
"""

from collections import Counter, defaultdict
from urllib.parse import quote

from core.knowledge.concept_roles import ROLE_SOURCE, with_roles
from core.knowledge.identifiers import binding_key, column_parts, independent_scope
from core.knowledge.model import (
    ConceptBinding,
    ConceptRelation,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
)
from core.knowledge.reference_reviews import ReferenceCase, ReferenceChoice
from core.sources.json_files import PARENT_ID, ROW_ID, SYSTEM

# A claim longer than this is a list of separate identifiers, not a composite key.
MAX_KEY_COLUMNS = 4


def natural_key(table: TableKnowledge) -> list[str]:
    """What identifies a row at one point in time: the verified key, less time partitions."""
    if not table.key_verified:
        return []
    return [c for c in table.key_columns if c not in table.temporal_partition_keys]


def claims(snapshot: KnowledgeSnapshot) -> dict[tuple[str, str], list[str]]:
    """(concept, table) -> the claimed columns, in the table's column order."""
    order = {t.id: [c.name for c in t.columns] for t in snapshot.tables}
    found: dict[tuple[str, str], set[str]] = defaultdict(set)
    for concept in snapshot.concepts:
        for identifier in concept.identifiers:
            table, column = column_parts(identifier)
            if column in order.get(table, []):
                found[(concept.name, table)].add(column)
    return {
        key: [c for c in order[key[1]] if c in columns] for key, columns in sorted(found.items())
    }


def uniqueness_candidates(snapshot: KnowledgeSnapshot) -> list[tuple[str, list[str]]]:
    """Claims that could make a table a concept's identity, if counted unique."""
    tables = {t.id: t for t in snapshot.tables}
    claimed = claims(snapshot)
    # A table whose key a concept claims is that concept's identity already.
    keyed = {
        table_id
        for (_, table_id), columns in claimed.items()
        if (key := natural_key(tables[table_id])) and set(key) <= set(columns)
    }
    seen = set()
    candidates = []
    for (_, table_id), columns in claimed.items():
        if table_id in keyed or len(columns) > MAX_KEY_COLUMNS:
            continue
        if (table_id, tuple(columns)) not in seen:
            seen.add((table_id, tuple(columns)))
            candidates.append((table_id, columns))
    return candidates


def _identity_columns(table: TableKnowledge, columns: list[str]) -> list[str] | None:
    key = natural_key(table)
    if key and set(key) <= set(columns):
        return key
    # A claim of the importer's row key alone, on a table keyed by a business key
    # (verify._business_key): the rows are the same instances, named as the key names
    # them, not by a number the import gave each record.
    if key and set(columns) <= {ROW_ID} and not set(key) & SYSTEM:
        return key
    if any(set(u) == set(columns) for u in table.unique_sets):
        return columns
    return None


def _label(table: TableKnowledge, columns: list[str]) -> str:
    named = {c.name: c.label or c.name for c in table.columns}
    return " · ".join(named.get(c, c) for c in columns)


def relations_as_seen(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """One person's view with each relation called by its columns' names as the view has them:
    named at publish on the whole knowledge, it may be by names they are not shown."""
    tables = {t.id: t for t in snapshot.tables}
    relations = []
    for relation in snapshot.concept_relations:
        label = _label(tables[relation.table], relation.columns)
        if label != relation.label:
            relation = relation.model_copy(update={"label": label, "i18n": {}})
        relations.append(relation)
    return snapshot.model_copy(update={"concept_relations": relations})


def _key_type(value: str) -> str:
    """Types with the same IRI key spelling; never equate numeric and textual keys."""
    value = "".join(value.lower().split())
    if value in {"string", "varchar"} or value.startswith("varchar("):
        return "text"
    if value in {"tinyint", "smallint", "int", "integer", "bigint"}:
        return "integer"
    if value.startswith(("array", "map", "struct", "row")):
        return ""
    return value


def _verified_reference(
    join: JoinKnowledge, tables: dict[str, TableKnowledge], parent_key: list[str]
) -> bool:
    child, parent = tables.get(join.child_table), tables.get(join.parent_table)
    if (
        child is None
        or parent is None
        or child.source_id != parent.source_id
        or not child.source_id
        or join.parent_unique is not True
        or join.coverage is None
        or not 0 < join.coverage <= 1
        or len(join.pairs) != len(parent_key)
        or len({c for c, _ in join.pairs}) != len(parent_key)
        or len({p for _, p in join.pairs}) != len(parent_key)
    ):
        return False
    child_types = {c.name: _key_type(c.type) for c in child.columns}
    parent_types = {c.name: _key_type(c.type) for c in parent.columns}
    return all(child_types.get(c) and child_types[c] == parent_types.get(p) for c, p in join.pairs)


def _scope(snapshot: KnowledgeSnapshot, concept: str, table: str, columns: list[str]) -> str:
    return snapshot.identity_scopes.get(binding_key(concept, table, columns)) or independent_scope(
        snapshot.project_id, concept, table, columns
    )


def joined_attribute_scopes(
    snapshot: KnowledgeSnapshot, concept: str, bindings: list[ConceptBinding]
) -> dict[str, str]:
    """One scope for the stated references of an attribute concept that a verified join
    pairs column to column (a unit's model and an advisory's id_model, two
    parts of the composite join between them): binding key -> the scope they share, the
    least of their own. Only for a concept no table is the identity of (a model code:
    nobody's issued instance list, so no issuer's scope is merged, and independent
    identities stay apart), single-column stated references (no join of their own, no
    scope a person granted), and a join measured as an inherited reference is (same
    source, parent unique, 0 < coverage <= 1, keys of one IRI type): the join's raw
    equality over its tuple says the two columns hold one value domain, not their names
    or a sample. Empty when nothing is joined."""
    if any(b.identity for b in bindings):
        return {}
    tables = {t.id: t for t in snapshot.tables}
    stated: dict[tuple[str, str], str] = {}
    for b in bindings:
        key = binding_key(concept, b.table, b.columns)
        if len(b.columns) == 1 and b.join is None and key not in snapshot.identity_scopes:
            stated[(b.table, b.columns[0])] = key
    root = {key: key for key in stated.values()}

    def find(key: str) -> str:
        while root[key] != key:
            root[key] = root[root[key]]
            key = root[key]
        return key

    for join in snapshot.joins:
        child, parent = tables.get(join.child_table), tables.get(join.parent_table)
        if (
            child is None
            or parent is None
            or join.parent_conditions
            or child.source_id != parent.source_id
            or not child.source_id
            or join.parent_unique is not True
            or join.coverage is None
            or not 0 < join.coverage <= 1
        ):
            continue
        child_types = {c.name: _key_type(c.type) for c in child.columns}
        parent_types = {c.name: _key_type(c.type) for c in parent.columns}
        for child_column, parent_column in join.pairs:
            a = stated.get((join.child_table, child_column))
            b = stated.get((join.parent_table, parent_column))
            kind = child_types.get(child_column)
            if a and b and kind and kind == parent_types.get(parent_column):
                root[find(a)] = find(b)
    groups: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for place, key in stated.items():
        groups[find(key)].append(place)
    shared: dict[str, str] = {}
    for places in groups.values():
        if len(places) < 2:
            continue
        least = min(_scope(snapshot, concept, table, [column]) for table, column in places)
        shared.update((binding_key(concept, table, [column]), least) for table, column in places)
    return shared


def one_population(
    snapshot: KnowledgeSnapshot,
    identity: dict[str, tuple[str, list[str]]],
    options: list[tuple[ConceptBinding, str]],
) -> list[tuple[ConceptBinding, str]]:
    """Of a reference's targets in several identity tables of its concept, the one target
    to take when those tables are one population: each joined to another of them one row
    to one on their identity columns (a device list and a device's health snapshot,
    1:1 on the device id), measured with a unique parent. The target most references
    point to, then by table: never a guess between unrelated issuers, which stay
    ambiguous (empty: no choice made)."""
    joins = {j.id: j for j in snapshot.joins}
    parents = {}
    for binding, scope in options:
        join = joins.get(binding.join or "")
        if join is None:
            return []
        parents[join.parent_table] = (binding, scope)
    if len(parents) < 2:
        return []
    keys = {t: tuple(identity[t][1]) for t in parents if t in identity}
    if len(keys) != len(parents):
        return []
    linked: dict[str, set[str]] = defaultdict(set)
    for j in snapshot.joins:
        if (
            j.child_table in keys
            and j.parent_table in keys
            and j.child_table != j.parent_table
            and j.cardinality == "1:1"
            and j.parent_unique is True
            and not j.parent_conditions
            and tuple(c for c, _ in j.pairs) == keys[j.child_table]
            and tuple(p for _, p in j.pairs) == keys[j.parent_table]
        ):
            linked[j.child_table].add(j.parent_table)
            linked[j.parent_table].add(j.child_table)
    # One population: every target reaches every other through such joins.
    start = next(iter(parents))
    seen, todo = {start}, [start]
    while todo:
        for other in linked[todo.pop()] - seen:
            seen.add(other)
            todo.append(other)
    if seen != set(parents):
        return []
    pointed = Counter(j.parent_table for j in snapshot.joins if j.parent_table in parents)
    chosen = min(parents, key=lambda t: (-pointed[t], t))
    return [parents[chosen]]


def identities(snapshot: KnowledgeSnapshot) -> dict[str, tuple[str, list[str]]]:
    """Table -> the concept its rows are, and the columns naming one: of the concepts
    claiming columns there, the one its key names, else the most widely held."""
    tables = {t.id: t for t in snapshot.tables}
    claimed = claims(snapshot)
    spread = Counter(name for name, _ in claimed)
    candidates = []
    for (name, table_id), columns in claimed.items():
        own = _identity_columns(tables[table_id], columns)
        if own is not None:
            by_key = own == natural_key(tables[table_id])
            candidates.append((not by_key, -spread[name], name, table_id, own))
    identity: dict[str, tuple[str, list[str]]] = {}
    for *_, name, table_id, own in sorted(candidates):
        identity.setdefault(table_id, (name, own))
    return identity


def parent_row_references(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """An array's `_parent_id` (json_files.PARENT_ID) names the record it was flattened
    out of: joined to that record's `_record_id`, it is claimed for the concept the
    parent's rows are (its identity, one column), and for no other. Which concept that
    is was the interpret model's reading of each array alone, and two analyses of the
    same unchanged arrays read it differently (a deleted-device record's hash lists
    read as a device's, a service's admin users' lists as another concept's,
    one in three arrays naming another concept than its parent's rows). A parent no
    concept is the identity of, or two parents, leave the analysis's claims as they are."""
    tables = {t.id: t for t in snapshot.tables}
    identity = identities(snapshot)
    parents: dict[str, set[str]] = defaultdict(set)
    for join in snapshot.joins:
        child = tables.get(join.child_table)
        own = identity.get(join.parent_table)
        if (
            child is None
            or join.parent_conditions
            or [tuple(p) for p in join.pairs] != [(PARENT_ID, ROW_ID)]
            or not any(c.name == PARENT_ID for c in child.columns)
            or own is None
            or len(own[1]) != 1
            or identity.get(join.child_table, (None,))[0] == own[0]
        ):
            continue
        parents[join.child_table].add(own[0])
    places = {
        f"{table}.{PARENT_ID}": next(iter(names))
        for table, names in parents.items()
        if len(names) == 1
    }
    if not places:
        return snapshot
    concepts = []
    for concept in snapshot.concepts:
        kept = {i for i in concept.identifiers if places.get(i, concept.name) == concept.name}
        kept |= {place for place, name in places.items() if name == concept.name}
        if kept != set(concept.identifiers):
            concept = concept.model_copy(update={"identifiers": sorted(kept)})
        concepts.append(concept)
    return snapshot.model_copy(update={"concepts": concepts})


def derive_concepts(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    # A concept of a role only is derived again below (concept_roles), its words in other
    # languages kept with its name.
    # One an analysis has since named columns of is the analysis's concept.
    roles_worded = {c.name: c.i18n for c in snapshot.concepts if c.source == ROLE_SOURCE}
    snapshot = snapshot.model_copy(
        update={
            "concepts": [
                c.model_copy(update={"source": ""}) if c.source == ROLE_SOURCE else c
                for c in snapshot.concepts
                if c.source != ROLE_SOURCE or c.identifiers
            ]
        }
    )
    tables = {t.id: t for t in snapshot.tables}
    concepts = {c.name: c for c in snapshot.concepts}
    scoped = snapshot.identifier_format == "scoped-v1"
    claimed = claims(snapshot)
    identity = identities(snapshot)

    bindings: dict[str, list[ConceptBinding]] = defaultdict(list)
    for table_id, (name, columns) in identity.items():
        bindings[name].append(ConceptBinding(table=table_id, columns=columns, identity=True))

    # References the measured joins show: into a table the concept is the identity of.
    measured: dict[tuple[str, str, tuple[str, ...]], ConceptBinding] = {}
    reference_options: dict[tuple[str, str, frozenset[str]], list[tuple[ConceptBinding, str]]] = (
        defaultdict(list)
    )
    reference_scopes: dict[str, str] = {}
    reference_problems: dict[str, list[str]] = defaultdict(list)
    review_cases: list[ReferenceCase] = []
    reviews = {review.key: review for review in snapshot.reference_reviews}
    for join in sorted(snapshot.joins, key=lambda j: (-(j.coverage or 0), j.id)):
        if join.parent_conditions or join.parent_table not in identity:
            continue
        name, parent_key = identity[join.parent_table]
        child_of = {parent: child for child, parent in join.pairs}
        if set(child_of) != set(parent_key):
            continue
        if identity.get(join.child_table, (None,))[0] == name:
            continue  # the same instances, recorded twice
        columns = [child_of[p] for p in parent_key]
        binding = ConceptBinding(
            table=join.child_table, columns=columns, join=join.id, coverage=join.coverage
        )
        if scoped:
            if not _verified_reference(join, tables, parent_key):
                continue
            reference_options[(name, join.child_table, frozenset(columns))].append(
                (binding, _scope(snapshot, name, join.parent_table, parent_key))
            )
            continue
        # Two joins into tables of the same concept name the same reference; the one
        # that found more of its parents speaks for it in the legacy namespace.
        measured.setdefault(
            (name, join.child_table, tuple(columns)),
            binding,
        )
    for (name, table, _), options in reference_options.items():
        # A reviewed reference scope can select its issuer. Without that decision,
        # measured joins may only agree on the same issuer AND ordered key.
        selected = [
            (binding, scope)
            for binding, scope in options
            if snapshot.identity_scopes.get(binding_key(name, table, binding.columns)) == scope
        ]
        choices = selected or one_population(snapshot, identity, options) or options
        targets = {(scope, tuple(binding.columns)) for binding, scope in choices}
        binding, scope = choices[0]
        if len(targets) != 1:
            case = ReferenceCase(
                concept=name,
                table=table,
                source_id=tables[table].source_id,
                columns=sorted(options[0][0].columns),
                choices=[
                    ReferenceChoice(
                        table=join.parent_table,
                        columns=[parent_of[column] for column in binding.columns],
                        reference_columns=binding.columns,
                        scope=scope,
                        join=join.id,
                        key_types=[
                            _key_type(
                                next(c.type for c in tables[table].columns if c.name == column)
                            )
                            for column in binding.columns
                        ],
                    )
                    for binding, scope in options
                    for join in snapshot.joins
                    if join.id == binding.join
                    for parent_of in [dict(join.pairs)]
                ],
            )
            binding = binding.model_copy(update={"aligned": False, "join": None})
            review_cases.append(case)
            reviewed = reviews.get(case.key)
            acknowledged = bool(
                reviewed and reviewed.outcome == "unlinked" and case.accepts(reviewed)
            )
            reference_problems[name].append(
                f"{tables[table].database}.{tables[table].name}의 "
                f"({', '.join(binding.columns)}) 참조가 여러 대상 개체 범위로 이어져 "
                + (
                    "검토 후 연결하지 않기로 했습니다."
                    if acknowledged
                    else "자동으로 연결하지 않았습니다."
                )
            )
        else:
            reference_scopes[binding_key(name, table, binding.columns)] = scope
        measured[(name, table, tuple(binding.columns))] = binding
    for (name, _, _), binding in measured.items():
        bindings[name].append(binding)
    # A column in a measured reference to one concept can still name another on its own
    # (a product's game_id is the game's too): only the same concept's claim is replaced.
    joined_columns = {(name, table, c) for name, table, columns in measured for c in columns}

    # References the analysis stated: each claimed column on its own, unless a measured
    # join already says what it points at. In the concept's own identity table, another
    # claimed column is a second identifier of the same row (a 3-letter country code).
    for (name, table_id), columns in claimed.items():
        own = identity.get(table_id)
        if own and own[0] == name:
            continue
        for column in columns:
            if (name, table_id, column) in joined_columns:
                continue
            bindings[name].append(ConceptBinding(table=table_id, columns=[column]))

    derived = []
    for name, concept in sorted(concepts.items()):
        mine = bindings.get(name, [])
        sizes = Counter(len(b.columns) for b in mine if b.identity)
        key_size = min(sizes, key=lambda n: (-sizes[n], n)) if sizes else 1
        problems = list(reference_problems[name])
        joined = joined_attribute_scopes(snapshot, name, mine) if scoped else {}
        aligned = []
        for binding in mine:
            fits = binding.aligned and (scoped or len(binding.columns) == key_size)
            scope = ""
            if scoped:
                key = binding_key(name, binding.table, binding.columns)
                scope = (
                    snapshot.identity_scopes.get(key)
                    or reference_scopes.get(key)
                    or joined.get(key)
                    or _scope(snapshot, name, binding.table, binding.columns)
                )
            aligned.append(binding.model_copy(update={"aligned": fits, "identity_scope": scope}))
            if not fits and not scoped:
                problems.append(
                    f"{binding.table}의 ({', '.join(binding.columns)})는 컬럼 "
                    f"{len(binding.columns)}개로 가리켜, 컬럼 {key_size}개로 식별하는 "
                    f"{concept.label}와 같은 개체로 잇지 않았습니다."
                )
        aligned.sort(key=lambda b: (not b.identity, b.table, b.columns))
        derived.append(
            concept.model_copy(
                update={"bindings": aligned, "key_size": key_size, "problems": problems}
            )
        )

    relations = []
    # A relation is derived again each time; its words in other languages (forms.py) stay
    # with its id, settled against its label where it is published.
    worded = {r.id: r.i18n for r in snapshot.concept_relations if r.i18n}
    for concept in derived:
        for own in (b for b in concept.bindings if b.identity and b.aligned):
            for other in derived:
                for ref in other.bindings:
                    if ref.table != own.table or ref.identity or not ref.aligned:
                        continue
                    relation_id = f"{concept.name}>{other.name}:{own.table}.{'+'.join(ref.columns)}"
                    relations.append(
                        ConceptRelation(
                            id=relation_id,
                            subject=concept.name,
                            object=other.name,
                            table=own.table,
                            columns=ref.columns,
                            label=_label(tables[own.table], ref.columns),
                            join=ref.join,
                            coverage=ref.coverage,
                            object_scope=ref.identity_scope,
                            i18n=worded.get(relation_id, {}),
                        )
                    )
    result = snapshot.model_copy(update={"concepts": derived, "concept_relations": relations})
    # Columns of one role across services: a concept's, or one of its own (concept_roles).
    roled = [
        c.model_copy(update={"i18n": roles_worded.get(c.name, {})})
        if c.source == ROLE_SOURCE and not c.i18n
        else c
        for c in with_roles(result)
    ]
    result = result.model_copy(update={"concepts": roled})
    result._reference_cases = review_cases
    return result


def entity_template(project_id: str, concept: str, columns: list[str], *, scope: str = "") -> str:
    """The IRI of one instance, the same from every table that holds its key."""
    parts = "/".join(f"{{{c}}}" for c in columns)
    path = f"entity-v1/{quote(scope, safe='')}" if scope else "entity"
    return f"urn:knoria:{project_id}:{path}/{quote(concept, safe='-_')}/{parts}"


def entity_iri(project_id: str, concept: str, key: list[str], *, scope: str = "") -> str:
    """The IRI `entity_template` makes for one instance's key values."""
    return entity_template(project_id, concept, [], scope=scope) + "/".join(
        quote(v, safe="") for v in key
    )
