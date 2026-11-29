"""The other names the documents give a knowledge item, proposed to it: where documents'
entities were judged the same as a concept, a term, a table's column (core.documents.links,
taken), their names the item does not hold yet are its synonyms to be, gathered across the
project's documents (영수증 in one, invoice in another, 청구서 in a third, all the one
concept) into one pending change set an editor applies or not. Nothing is changed until
then: the knowledge's words are a person's (knowledge growth, 2026-11-20)."""

from collections.abc import Iterable

from core.documents.links import DocumentLinks
from core.documents.model import DocumentAnalysis
from core.knowledge.edit import Change, ColumnUpdate, ConceptUpdate, TermUpdate
from core.knowledge.meanings import normalised
from core.knowledge.model import KnowledgeSnapshot

# The other names one item is proposed at most.
MOST = 12


def proposed_synonyms(
    snapshot: KnowledgeSnapshot, read: Iterable[tuple[DocumentAnalysis, DocumentLinks]]
) -> tuple[list[Change], dict[int, list[str]]]:
    """The changes giving each item the names documents call it by that it lacks, and each
    change's evidence (the documents saying them)."""
    concepts = {c.name: c for c in snapshot.concepts}
    terms = {t.term: t for t in snapshot.terms}
    columns = {f"{t.id}.{c.name}": (t, c) for t in snapshot.tables for c in t.columns}
    names: dict[tuple[str, str], dict[str, str]] = {}
    said_in: dict[tuple[str, str, str], set[str]] = {}
    for analysis, links in read:
        entities = {e.id: e for e in analysis.entities}
        for link in links.links:
            entity = entities.get(link.entity)
            if entity is None or link.status != "accepted" or link.relation != "same":
                continue
            key = (link.kind, link.item)
            for name in (entity.name, *entity.aliases):
                if name.strip():
                    names.setdefault(key, {}).setdefault(normalised(name), name.strip())
                    said_in.setdefault((*key, normalised(name)), set()).add(analysis.document_id)
    changes: list[Change] = []
    evidence: dict[int, list[str]] = {}
    for (kind, item), found in sorted(names.items()):
        before = len(changes)
        new: list[str] = []
        if kind == "concept" and item in concepts:
            held = concepts[item]
            own = [held.label, held.name, *held.synonyms]
            new = _new(found, own)
            if new:
                changes.append(ConceptUpdate(concept=item, synonyms=[*held.synonyms, *new]))
        elif kind == "term" and item in terms:
            held_term = terms[item]
            new = _new(found, [held_term.term, *held_term.synonyms])
            if new:
                changes.append(TermUpdate(term=item, synonyms=[*held_term.synonyms, *new]))
        elif kind == "column" and item in columns:
            table, column = columns[item]
            new = _new(found, [column.name, column.label, *column.synonyms])
            if new:
                changes.append(
                    ColumnUpdate(
                        table=table.id, column=column.name, synonyms=[*column.synonyms, *new]
                    )
                )
        if len(changes) > before:
            taken = {normalised(n) for n in new}
            evidence[before] = sorted(
                {d for n in taken for d in said_in.get((kind, item, n), set())}
            )
    return changes, evidence


def _new(found: dict[str, str], own: Iterable[str]) -> list[str]:
    """The names found the item does not hold already (as written, compared normalised)."""
    held = {normalised(n) for n in own if n}
    return [name for key, name in sorted(found.items()) if key not in held][:MOST]
