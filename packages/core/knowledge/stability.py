"""What a candidate version unsettles of the active one on tables whose data did not change:
references aligned there and not here, and a concept gaining identity tables. Read by the
`carried` check before a candidate is handed off (scripts/ops/versions.py), beside the
person edits it lost: an analysis re-reading unchanged tables should change neither
(2026-10-25 U-review: v138 unaligned eight JAI device references, two eval questions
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
