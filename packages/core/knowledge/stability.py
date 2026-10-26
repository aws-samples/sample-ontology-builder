"""What a candidate version unsettles of the active one on tables whose data did not change:
references aligned there and not here, and a concept gaining identity tables. Read by the
`carried` check before a candidate is handed off (scripts/ops/versions.py), beside the
person edits it lost: an analysis re-reading unchanged tables should change neither
(2026-10-25 U-review: v138 unaligned eight KAI device references, two eval questions
then moved)."""

from core.knowledge.merge import _same_evidence
from core.knowledge.model import KnowledgeSnapshot


def concept_regressions(active: KnowledgeSnapshot, candidate: KnowledgeSnapshot) -> list[str]:
    """Each regression said in a line: `unaligned concept table(columns)` (aligned in the
    active version), or `identity concept table(columns)` (an established concept become
    the identity of a table another concept was the identity of), for tables of
    unchanged evidence only."""
    before = {t.id: t for t in active.tables}
    names = {t.id: f"{t.database}.{t.name}" for t in candidate.tables}
    unchanged = {
        t.id
        for t in candidate.tables
        if t.id in before
        and before[t.id].source_id == t.source_id
        and _same_evidence(before[t.id], t)
    }
    was = {
        (c.name, b.table, tuple(b.columns)): b
        for c in active.concepts
        for b in c.bindings
        if b.table in unchanged
    }
    # The concept each unchanged table was the identity of, and the concepts that had one.
    owner = {b.table: c.name for c in active.concepts for b in c.bindings if b.identity}
    known = {c.name for c in active.concepts if any(b.identity for b in c.bindings)}
    found: list[str] = []
    for concept in candidate.concepts:
        for binding in concept.bindings:
            if binding.table not in unchanged:
                continue
            key = (concept.name, binding.table, tuple(binding.columns))
            old = was.get(key)
            where = f"{concept.name} {names[binding.table]}({', '.join(binding.columns)})"
            if old is not None and old.aligned and not binding.aligned:
                found.append(f"unaligned {where}")
            # An established concept taking a table another concept was the identity of
            # (a deleted-device record read as a device), not a name new to the version.
            if (
                binding.identity
                and concept.name in known
                and owner.get(binding.table, concept.name) != concept.name
            ):
                found.append(f"identity {where}")
    return sorted(found)


def dropped_bindings(active: KnowledgeSnapshot, candidate: KnowledgeSnapshot) -> list[str]:
    """`dropped concept table(columns)`: an aligned binding, on a table of unchanged
    evidence, of a concept both versions hold, gone from the candidate altogether (a
    game's reference to a product's game_id). Said beside concept_regressions, not
    blocking: the analysis's claims still churn this way (2026-10-25: v129 to v138 had
    57), and each one is a person's to look at."""
    before = {t.id: t for t in active.tables}
    names = {t.id: f"{t.database}.{t.name}" for t in candidate.tables}
    unchanged = {
        t.id
        for t in candidate.tables
        if t.id in before
        and before[t.id].source_id == t.source_id
        and _same_evidence(before[t.id], t)
    }
    present = {(c.name, b.table, tuple(b.columns)) for c in candidate.concepts for b in c.bindings}
    held = {c.name for c in candidate.concepts}
    return sorted(
        f"dropped {c.name} {names[b.table]}({', '.join(b.columns)})"
        for c in active.concepts
        if c.name in held
        for b in c.bindings
        if b.table in unchanged and b.aligned and (c.name, b.table, tuple(b.columns)) not in present
    )


def blocking_drops(active: KnowledgeSnapshot, candidate: KnowledgeSnapshot) -> list[str]:
    """Of dropped_bindings, those that block a hand-off: a concept issuing instances (one
    with an identity table in the active version: a customer, a user) losing a reference
    no concept of the candidate claims at all (a device's customer id left to nothing:
    its default filter and its row rules then miss the table). One the candidate claims
    for another concept is a reading of it, said but not blocking; so is one of a table
    the candidate still refers to that concept from by a measured join on other columns
    (a device's profile name, beside its profile id joined to the profile table: the
    table still reaches the profile)."""
    issuing = {c.name for c in active.concepts if any(b.identity for b in c.bindings)}
    claimed = {i for c in candidate.concepts for i in c.identifiers}
    joined = {
        (c.name, b.table)
        for c in candidate.concepts
        for b in c.bindings
        if not b.identity and b.aligned and b.join is not None
    }
    tables = {f"{t.database}.{t.name}": t.id for t in candidate.tables}
    found = []
    for line in dropped_bindings(active, candidate):
        _, name, place = line.split(" ", 2)
        table, columns = place[:-1].split("(", 1)
        table_id = tables.get(table)
        if name not in issuing or table_id is None or (name, table_id) in joined:
            continue
        if not any(f"{table_id}.{c}" in claimed for c in columns.split(", ")):
            found.append(line)
    return found
