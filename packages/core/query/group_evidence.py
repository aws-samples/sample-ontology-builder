"""Find a local breakdown for a document measure without changing its calculation."""

import re

from core.knowledge.join_scope import holds_on_newest
from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.held import HeldDefinition
from core.query.join_contract import VERSION, signature
from core.query.spec import Measure
from core.query.words import bounded


def verified_reference(
    snapshot: KnowledgeSnapshot, edge: JoinKnowledge, parent: TableKnowledge, child: TableKnowledge
) -> bool:
    if (
        edge.child_table != child.id
        or edge.parent_table != parent.id
        or parent.id == child.id
        or len(edge.pairs) != 1
        or edge.parent_conditions
        or edge.aligned_on
        or not edge.parent_unique
        or edge.parent_repeats
    ):
        return False
    ref, key = edge.pairs[0]
    proof = edge.verification
    if (
        not parent.key_verified
        or parent.key_columns != [key]
        or proof is None
        or proof.contract != VERSION
        or proof.signature != signature(edge.pairs, [])
        or proof.project_id != snapshot.project_id
        or proof.source_id != parent.source_id
        or proof.source_id != child.source_id
        or proof.child_sampled
        or not proof.all_child_rows_matched
        or not proof.parent_complete
        or not holds_on_newest(edge, parent)
        or proof.parent_scope
        or proof.child_scope
    ):
        return False
    columns = {c.name: c for c in child.columns}
    keys = {c.name: c for c in parent.columns}
    return (
        key in keys
        and ref in columns
        and keys[key].type == proof.parent_types.get(key)
        and columns[ref].type == proof.child_types.get(ref)
    )


def mentions(text: str, name: str) -> bool:
    """Whether `text` says `name`: as a word of its own, or contained in a script written
    without spaces between words or with a particle right after one (words.bounded)."""
    wanted, said = name.strip().casefold(), text.casefold()
    if not bounded(wanted):
        return wanted in said
    return bool(wanted and re.search(rf"(?<!\w){re.escape(wanted)}(?!\w)", said))


def group_hint(snapshot: KnowledgeSnapshot, held: HeldDefinition) -> dict[str, dict[str, str]]:
    """Suggest a key only if the writer needs this entity. Never impose a dimension."""
    if not held.whole or held.kind != "measures" or len(held.measures) != 1:
        return {}
    m = held.measures[0]
    if not m.column or m != Measure(
        table=held.table, column=m.column, aggregation="avg", label=m.label
    ):
        return {}
    from core.query.document_held import document_id

    docs = [
        d
        for d in snapshot._document_definitions
        if document_id(d.document_id, d.word) == held.id and d.word == held.term
    ]
    if len(docs) != 1:
        return {}
    doc = docs[0]
    if doc._weight:
        from core.query.calculation_review import current_weight

        if not current_weight(snapshot, doc):
            return {}
        route = doc._weight.route
        return {
            "group_key_if_requested": {
                "table": route.table,
                "column": route.group_key,
                "count_each": "subject_per_group" if doc._weight.policy == "once" else "link",
                "subject": route.subject_reference,
            }
        }
    calc = doc.calculation
    if (
        not calc
        or not calc.held
        or calc.held.get("id") != held.id
        or calc.held.get("table") != held.table
        or calc.why
        or calc.lacks
        or calc.pair
        or doc.metrics
        or doc.terms
        or not doc.quotes
    ):
        return {}
    tables = {t.id: t for t in snapshot.tables}
    child = tables.get(held.table)
    if child is None or not any(c.name == m.column for c in child.columns):
        return {}
    keys = {c.name: c for c in child.columns if c.role == "identifier"}
    written = {key for key in keys if mentions(doc.formula, key)}
    edges = {e.id: e for e in snapshot.joins if e.child_table == child.id}
    candidates = set()
    for concept in snapshot.concepts:
        names = [concept.name, concept.label, *concept.synonyms]
        if not any(mentions(q, n) for q in doc.quotes for n in names if len(n.strip()) > 1):
            continue
        for binding in concept.bindings:
            if (
                binding.table != child.id
                or binding.identity
                or not binding.aligned
                or not binding.identity_scope
                or not binding.join
                or binding.join not in edges
            ):
                continue
            edge = edges[binding.join]
            parent = tables.get(edge.parent_table)
            if not parent or not verified_reference(snapshot, edge, parent, child):
                continue
            ref, key = edge.pairs[0]
            if (
                ref not in keys
                or binding.columns != [ref]
                or not any(
                    b.identity
                    and b.aligned
                    and b.table == parent.id
                    and b.columns == [key]
                    and b.identity_scope == binding.identity_scope
                    for b in concept.bindings
                )
            ):
                continue
            # Coincident ID sets can produce several lossless joins. Require the
            # source itself to name the referenced table and key together.
            source = keys[ref].source_description
            if not re.search(
                rf"(?<!\w){re.escape(parent.name)}\s*\(\s*{re.escape(key)}\s*\)", source, re.I
            ):
                continue
            candidates.add((concept.name, ref, parent.id))
    if len(candidates) != 1:
        return {}
    entity, column, _ = candidates.pop()
    if written and written != {column}:
        return {}
    return {"group_key_if_requested": {"entity": entity, "table": child.id, "column": column}}
