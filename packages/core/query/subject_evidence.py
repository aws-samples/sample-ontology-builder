"""Names of the subject represented by a link-table reference.

The subject's facts may live in a one-to-one extension of its identity table.
A matching ID set alone does not make that extension a source of its facts.
"""

import re
from collections import defaultdict

from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.query.group_evidence import verified_reference


def _extension(
    view: KnowledgeSnapshot, facts: TableKnowledge, owner: TableKnowledge, key: str
) -> bool:
    """Both primary keys and both directions of the correspondence are measured."""
    if len(facts.key_columns) != 1:
        return False
    fact_key = facts.key_columns[0]
    source = next((c.source_description for c in facts.columns if c.name == fact_key), "")
    # Accept a structured reference or a source FK annotation naming both keys.
    table, column = re.escape(owner.name), re.escape(key)
    if not (
        re.search(rf"(?<!\w){table}\s*\(\s*{column}\s*\)", source, re.I)
        or re.search(rf"(?<!\w){column}\s+\w+\s+{table}\s*\(FK\)", source, re.I)
    ):
        return False
    return all(
        any(
            edge.cardinality == "1:1"
            and edge.pairs == [(a, b)]
            and verified_reference(view, edge, parent, child)
            for edge in view.joins
        )
        for child, parent, a, b in ((facts, owner, fact_key, key), (owner, facts, key, fact_key))
    )


def subject_names(view: KnowledgeSnapshot, parent: str) -> dict[tuple[str, str], set[str]]:
    """Only add a concept name to the reference that represents that subject.

    Require the direct join used in the calculation as well as the binding to
    the owner. No new joins are inferred, and identity scopes stay separate.
    """
    tables = {t.id: t for t in view.tables}
    facts = tables.get(parent)
    if not facts:
        return {}
    edges = {e.id: e for e in view.joins}
    direct = {
        (e.child_table, e.pairs[0][0])
        for e in view.joins
        if e.parent_table == parent
        and e.child_table in tables
        and verified_reference(view, e, facts, tables[e.child_table])
    }
    if not direct:
        return {}
    names: dict[tuple[str, str], set[str]] = defaultdict(set)
    for concept in view.concepts:
        owners = {
            (b.table, b.columns[0]): b.identity_scope
            for b in concept.bindings
            if b.identity and b.aligned and b.identity_scope and len(b.columns) == 1
        }
        if len(facts.key_columns) != 1 or (parent, facts.key_columns[0]) not in owners:
            continue
        for b in concept.bindings:
            if b.identity or not b.aligned or not b.join or len(b.columns) != 1:
                continue
            ref = b.columns[0]
            if (b.table, ref) not in direct:
                continue
            child = tables[b.table]
            edge = edges.get(b.join)
            if not edge or edge.parent_table not in tables:
                continue
            owner = tables[edge.parent_table]
            if not verified_reference(view, edge, owner, child):
                continue
            column, key = edge.pairs[0]
            if (
                column != ref
                or not b.identity_scope
                or owners.get((owner.id, key)) != b.identity_scope
            ):
                continue
            link = next(c for c in child.columns if c.name == ref)
            if link.role != "identifier":
                continue
            source = link.source_description
            if not re.search(
                rf"(?<!\w){re.escape(owner.name)}\s*\(\s*{re.escape(key)}\s*\)", source, re.I
            ):
                continue
            if owner.id != parent and not _extension(view, facts, owner, key):
                continue
            names[b.table, ref].update([concept.name, concept.label, *concept.synonyms])
    return dict(names)
