"""Metrics of several services under one name: told apart by their tables' business words,
the words they share given to the registry's count where one is their home.

An analysis names each table's metrics on its own, and the tables of every service count
the same things: each service's device table is "단말 수", its synonyms "기기 수", "단말
대수". A question naming no service ("the customer's devices by model") then lands on
whichever service's metric the model reads first, paired with another table's columns
(2026-10-28 eval: one service's region copy, its synonyms the registry's own,
was read beside the registry's model column and refused as a join no row meets). The
knowledge already knows which tables are whose (concept_roles.service_groups, a
flattened child its parent's) and which of them is every service's registry: the table
of a concept's instances that every other service's table of them joins one to one, all
their rows found there (registry_of, the rule service_choice reads a registry by).

Here, after an analysis is merged over the knowledge (before people's edits are
replayed, so their words win), on the metrics of the tables analysed:

- a word naming valid metrics on tables of two services or more is the registry's count
  of a concept when it names counts of that concept on tables of two services or more and
  the concept has a registry (its count: valid, no condition, no ratio, the instances
  counted): no other metric's then, and the registry's count's if it was not; a word
  with no such home stays where it is, asked back when a question says it
  (name_collisions, service_choice);
- a metric whose label names valid metrics on tables of two services or more, or on two
  copies of one table (labels.table_families: a region's copy), has the shortest business
  words telling its table from theirs after its label (_marks: "단말 수 · Alpha", "단말
  수 · Alpha US"), never a physical name, within a name's length (labels.a_name); its
  label stays one of its names, but where the registry's count took the word.

Words are compared as semantics._norm reads them; metrics a person's edit or term names
are left as they are (time_partitions.named_metrics). The forms in other languages of
the metrics changed no longer fit their words (forms.basis) and are written again after
the version is published (application/knowledge/translation.py).
"""

import re
from collections import defaultdict
from collections.abc import Iterable

from core.knowledge.concept_roles import service_groups
from core.knowledge.counted import counts_rows
from core.knowledge.labels import a_name, table_families
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.knowledge.semantics import _heads, _norm
from core.knowledge.time_partitions import named_metrics
from core.sources.json_files import SYSTEM

# A registry holds the rows of another service's table when this share of them or more
# finds its row there (the join's measured coverage).
REGISTRY_COVERAGE = 0.95

# What a label names its table by when it is told apart.
MARK = " · "


def registry_of(
    snapshot: KnowledgeSnapshot, own: Iterable[str], others: Iterable[Iterable[str]]
) -> bool:
    """Whether tables `own` are a registry of every service's rows: each of `others` (a
    service's tables) has one whose rows all find theirs in `own` (a 1:1 join into it,
    measured to cover REGISTRY_COVERAGE of them or more)."""
    own = set(own)
    covered = {
        j.child_table
        for j in snapshot.joins
        if j.cardinality == "1:1"
        and j.parent_table in own
        and (j.coverage or 0) >= REGISTRY_COVERAGE
    }
    listed = [set(o) for o in others]
    return bool(listed) and all(o & covered for o in listed)


def table_services(snapshot: KnowledgeSnapshot) -> dict[str, str]:
    """Table id -> the service group holding it (concept_roles.service_groups); a
    flattened child no term holds is its parent's (a join on its structural parent key),
    and a table of neither is in none."""
    found = {t: g.name for t, g in service_groups(snapshot).items()}
    parent = {
        j.child_table: j.parent_table
        for j in snapshot.joins
        if len(j.pairs) == 1
        and j.pairs[0][0].lower() in {s.lower() for s in SYSTEM}
        and j.child_table != j.parent_table
    }
    for table in list(parent):
        seen = {table}
        at = table
        while at not in found and at in parent and parent[at] not in seen:
            at = parent[at]
            seen.add(at)
        if table not in found and at in found:
            found[table] = found[at]
    return found


def _instances(snapshot: KnowledgeSnapshot) -> dict[str, dict[str, set[str]]]:
    """Concept -> its tables of instances (an identity binding of its own columns, not a
    structural one) -> the columns holding the instance's key."""
    found: dict[str, dict[str, set[str]]] = defaultdict(dict)
    for concept in snapshot.concepts:
        for b in concept.bindings:
            if (
                b.identity
                and b.aligned
                and b.columns
                and not any(c.startswith("_") for c in b.columns)
            ):
                found[concept.name].setdefault(b.table, set()).update(b.columns)
    return found


def _counts(snapshot: KnowledgeSnapshot, m: MetricKnowledge, held: dict[str, set[str]]) -> bool:
    """Whether `m` counts the instances on its table (`held`: a concept's tables of
    instances): a valid count, no condition, no ratio, of the key's column or the rows."""
    if (
        m.status != "valid"
        or m.table not in held
        or m.filters
        or m.divide_by
        or m.aggregation not in ("count", "count_distinct")
    ):
        return False
    if m.aggregation == "count_distinct" and m.target_column in held[m.table]:
        return True
    return counts_rows(snapshot.table(m.table), m)


def registry_counts(snapshot: KnowledgeSnapshot) -> dict[str, MetricKnowledge]:
    """Concept -> its registry's count (the one metric counting its instances on the one
    table of them that registry_of reads as every service's), for each concept that has
    one."""
    services = table_services(snapshot)
    found = {}
    for concept, held in _instances(snapshot).items():
        by_service: dict[str, set[str]] = defaultdict(set)
        for table in held:
            if table in services:
                by_service[services[table]].add(table)
        registries = [
            table
            for table in held
            if table in services
            and registry_of(
                snapshot,
                {table},
                [ts for s, ts in by_service.items() if s != services[table]],
            )
        ]
        if len(registries) != 1:
            continue
        counting = [
            m for m in snapshot.metrics if m.table == registries[0] and _counts(snapshot, m, held)
        ]
        if len(counting) == 1:
            found[concept] = counting[0]
    return found


def _words(label: str) -> list[str]:
    """A label's words as written (letters and digits; its parentheses dropped)."""
    return re.findall(r"[0-9A-Za-z가-힣]+", label)


def _marks(
    snapshot: KnowledgeSnapshot,
    group: list[str],
    services: dict[str, str],
    family: dict[str, set[str]],
) -> dict[str, str]:
    """Table id -> the shortest business words telling it from the other tables of
    `group` (tables of metrics named alike): its service where no other is of it; where
    the others of its service are copies of it (labels.table_families), its service and
    the words of its label theirs lack (a region: "KME EU"); else its label, else its
    service. Never its physical name, never parentheses (semantics._heads reads a final
    "(x)" as another name). A table no mark tells apart is left out."""
    found: dict[str, str] = {}
    for table_id in group:
        service = services.get(table_id, "")
        own_service = [t for t in group if t != table_id and services.get(t) == service]
        label = " ".join(_words(snapshot.table(table_id).label))
        if service and not own_service:
            found[table_id] = service
        elif service and all(t in family.get(table_id, ()) for t in own_service):
            theirs = {w.lower() for t in own_service for w in _words(snapshot.table(t).label)}
            own = [w for w in _words(snapshot.table(table_id).label) if w.lower() not in theirs]
            found[table_id] = " ".join(dict.fromkeys([service, *own])) if own else label
        else:
            found[table_id] = label or service
    seen: dict[str, int] = defaultdict(int)
    for mark in found.values():
        seen[_norm(mark)] += 1
    return {t: m for t, m in found.items() if m and seen[_norm(m)] == 1}


def told_apart(snapshot: KnowledgeSnapshot, analysed: Iterable[str]) -> KnowledgeSnapshot:
    """The snapshot with the metrics of the `analysed` tables named apart from other
    services' (module docstring)."""
    tables = set(analysed)
    services = table_services(snapshot)
    valid = [m for m in snapshot.metrics if m.status == "valid"]
    by_word: dict[str, list[MetricKnowledge]] = defaultdict(list)
    for m in valid:
        # In the order they are written: the words a registry's count is given keep it.
        heads = _heads(m)
        written = [_norm(m.label), *sorted(heads - {_norm(m.label)})]
        for word in dict.fromkeys([*written, *(_norm(s) for s in m.synonyms if s.strip())]):
            by_word[word].append(m)
    family = {
        t.id: {o.id for o in group} - {t.id}
        for group in table_families(snapshot.tables)
        for t in group
    }
    instances = _instances(snapshot)
    homes = registry_counts(snapshot)

    def spread(named: list[MetricKnowledge]) -> int:
        return len({services[m.table] for m in named if m.table in services})

    # Each word of two services or more -> the registry's count it goes to, None where no
    # registry's count is its home (it stays where it is: the ask-back reads it).
    shared: dict[str, str | None] = {}
    for word, named in by_word.items():
        if spread(named) < 2:
            continue
        home = None
        for concept, count in homes.items():
            counting = [m for m in named if _counts(snapshot, m, instances[concept])]
            if spread(counting) >= 2:
                home = count.id
        shared[word] = home
    keep = named_metrics(snapshot)
    gained: dict[str, list[str]] = defaultdict(list)
    for word, home in shared.items():
        if home is not None:
            gained[home].append(word)
    marks: dict[str, dict[str, str]] = {}

    out = []
    for m in snapshot.metrics:
        if m.table not in tables or m.id in keep or m.status != "valid":
            out.append(m)
            continue
        label = _norm(m.label)
        holders = by_word.get(label, [])
        group = sorted({h.table for h in holders})
        apart = label in shared or any(h.table in family.get(m.table, ()) for h in holders)
        update: dict[str, object] = {}
        # A word gone to the registry's count is no other's.
        words = [s for s in m.synonyms if shared.get(_norm(s)) in (None, m.id)]
        if apart and len(group) > 1:
            if label not in marks:
                marks[label] = _marks(snapshot, group, services, family)
            mark = marks[label].get(m.table)
            marked = f"{m.label.strip()}{MARK}{mark}" if mark else ""
            if marked and a_name(marked):
                update["label"] = marked
                # Its label stays a name of it unless the registry's count took the word.
                if shared.get(label) in (None, m.id) and label not in {_norm(w) for w in words}:
                    words.append(m.label.strip())
        said = {_norm(w) for w in [str(update.get("label", m.label)), *words]}
        for word in gained.get(m.id, []):
            if word not in said:
                written = next(
                    w for h in by_word[word] for w in [h.label, *h.synonyms] if _norm(w) == word
                )
                words.append(written.strip())
                said.add(word)
        if words != m.synonyms:
            update["synonyms"] = words
        out.append(m.model_copy(update=update) if update else m)
    return snapshot.model_copy(update={"metrics": out})
