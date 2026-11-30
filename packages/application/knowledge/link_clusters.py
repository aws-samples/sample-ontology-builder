"""The things several documents name that the knowledge holds no item of, proposed as its
words: a product, a service, a program each document reads under its own names ("Knox
E-FOTA", "E-FOTA", "KE"), tied to the data its entities were judged to be about.

The documents' entities of a kind the knowledge does not hold (a proposed class) are
gathered by their names and other names across the project's documents: two entities
sharing a name, normalised, are one thing. One named in two documents or more whose
entities were judged about some table or column of the data (core.documents.links: a
link of any relation, at TIED or surer) is proposed as a term: its most used name, its
other names as synonyms, the tables most often linked as what it refers to, and what a
document says of it as its meaning. A person applies it or not (knowledge growth): the
knowledge's words stay theirs, and a term changes what a question is read with.
"""

import re
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime

from core.documents.links import DocumentLinks
from core.documents.model import DocumentAnalysis
from core.knowledge.edit import Change, TermAdd
from core.knowledge.meanings import normalised
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge, TermRef

# How sure a link is to tie a thing to the data, the documents that must name it, and the
# tables one term refers to at most.
TIED = 0.45
DOCUMENTS = 2
# A name shaped as a field of the data (camelCase, dotted, snake_case): a column's word,
# not a thing of its own (its synonyms are proposed to the column, link_synonyms).
FIELD = re.compile(r"^[a-z][A-Za-z0-9]*[A-Z_.][A-Za-z0-9_.]*$|^[a-z0-9]+(?:[._][a-z0-9]+)+$")
MOST_TABLES = 5
# The column roles whose values are categories a document may name (a status, a type).
CATEGORY_ROLES = frozenset({"code", "dimension"})
MOST_SYNONYMS = 8


def proposed_terms(
    snapshot: KnowledgeSnapshot, read: Iterable[tuple[DocumentAnalysis, DocumentLinks]]
) -> tuple[list[Change], dict[int, list[str]]]:
    """The terms to propose for things documents name that the knowledge does not, and
    each one's evidence (the documents naming it)."""
    held = _known_names(snapshot)
    tables = {t.id for t in snapshot.tables}
    parent: dict[str, str] = {}

    def find(name: str) -> str:
        while parent.setdefault(name, name) != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    said: list[tuple[str, str, str, list[str], str]] = []  # (doc, entity, name, keys, meaning)
    tied: dict[tuple[str, str], Counter[str]] = {}
    for analysis, links in read:
        # An entity taken as the same as a knowledge item is that item's (link_synonyms).
        taken = {
            link.entity
            for link in links.links
            if link.status == "accepted" and link.relation == "same"
        }
        # What a statement says of one entity alone, or one naming it in its words.
        about: dict[str, str] = {}
        names_of = {e.id: e.name for e in analysis.entities}
        for s in analysis.statements:
            for e in s.entities:
                if len(s.entities) == 1 or names_of.get(e, "\0") in s.text:
                    about.setdefault(e, s.text)
        for entity in analysis.entities:
            if not entity.proposed_concept or FIELD.match(entity.name) or entity.id in taken:
                continue
            keys = [k for k in (normalised(n) for n in (entity.name, *entity.aliases)) if k]
            if not keys:
                continue
            for key in keys[1:]:
                parent[find(key)] = find(keys[0])
            said.append(
                (analysis.document_id, entity.id, entity.name, keys, about.get(entity.id, ""))
            )
        for link in links.links:
            if link.confidence < TIED or link.kind not in {"table", "column"}:
                continue
            table = link.item if link.kind == "table" else link.item.rpartition(".")[0]
            if table in tables:
                tied.setdefault((analysis.document_id, link.entity), Counter())[table] += 1
    groups: dict[str, list[tuple[str, str, str, list[str], str]]] = {}
    for item in said:
        groups.setdefault(find(item[3][0]), []).append(item)
    changes: list[Change] = []
    evidence: dict[int, list[str]] = {}
    now = datetime.now(UTC)
    for members in groups.values():
        documents = sorted({doc for doc, *_ in members})
        names = Counter(name for _, _, name, _, _ in members)
        if len(documents) < DOCUMENTS or any(normalised(n) in held for n in names):
            continue
        refers: Counter[str] = Counter()
        for doc, entity, *_ in members:
            refers.update(tied.get((doc, entity), Counter()))
        if not refers:
            continue
        term = names.most_common(1)[0][0]
        meaning = next((m for *_, m in members if m), "") or f"문서들이 말하는 {term}"
        others = [n for n, _ in names.most_common() if normalised(n) != normalised(term)]
        changes.append(
            TermAdd(
                term=TermKnowledge(
                    term=term,
                    meaning=meaning[:500],
                    refers=[TermRef(table=t) for t, _ in refers.most_common(MOST_TABLES)],
                    synonyms=others[:MOST_SYNONYMS],
                    source="document-links",
                    added_by="document-links",
                    added_at=now,
                    # A thing the documents name, about these tables: no service or
                    # group of them (concept_roles.scope_terms). Read as one, nine such
                    # terms made the services a question is asked back with.
                    describes_tables=True,
                )
            )
        )
        evidence[len(changes) - 1] = documents
    return changes, evidence


def _known_names(snapshot: KnowledgeSnapshot) -> set[str]:
    """Every name the knowledge already gives an item (normalised): a concept's, term's,
    table's or metric's, and a column's or one of its values' (a status a document names,
    "Good", "Normal", is a value of the data; a screen's "MODEL" a column's word: their
    words are the column's synonyms and value labels, never a term of their own, which
    a question saying "good" would be read by)."""
    found = [
        *(n for c in snapshot.concepts for n in (c.name, c.label, *c.synonyms)),
        *(n for t in snapshot.terms for n in (t.term, *t.synonyms)),
        *(n for t in snapshot.tables for n in (t.name, t.label)),
        *(n for m in snapshot.metrics for n in (m.name, m.label, *m.synonyms)),
        *(
            n
            for t in snapshot.tables
            for c in t.columns
            for n in (
                c.name,
                c.label,
                *c.synonyms,
                *(c.values if c.role in CATEGORY_ROLES else ()),
                *c.value_labels,
            )
        ),
    ]
    return {normalised(n) for n in found if n}
