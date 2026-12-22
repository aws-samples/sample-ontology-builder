"""What the documents say about an answer, read from the files their graphs are written from.

A published document's analysis, and its links to the knowledge, are kept as files, and its
graph is written from those two alone (core.documents.rdf.document_graph). A question needs
a few statements of a few documents. Asked of the graph they took 0.5-3 s, and 3-15 s after
a while unused: past the 3 s a question waits for the rules of its tables, which it was then
written without (7 of the 16 reads of 2026-12-22). They are the same rows read here, in an
order of their own: by what was asked, first things first, then as the documents say them.
"""

from collections.abc import Sequence
from typing import Any, NamedTuple

from core.documents.evidence import TEXTS
from core.documents.model import DocumentAnalysis
from core.documents.rdf import document_node, entity_nodes
from core.documents.texts import shown_texts
from core.knowledge.model import KnowledgeSnapshot

# The rows read of each way a statement is found (about an entity asked, defining a word
# asked, linked to an item asked), the first of them in their order. The graph's queries
# gave 32 each, whichever came first (evidence_sparql): enough here that a cut leaves out
# only what stands far behind, and the question never waits on how much documents say.
MOST_ROWS = 2_000


class Said(NamedTuple):
    """One statement of a document, as its graph holds it."""

    kind: str
    text: str
    term: str
    # The nodes of the entities it is about.
    about: tuple[str, ...]
    quote: str
    segment: int
    # Its words in other languages, as one binding of the graph's gives them.
    texts: str


class Sheet(NamedTuple):
    """What one analysis of a document holds that an answer's evidence is read from."""

    document_id: str
    name: str
    said: tuple[Said, ...]
    # An entity's node -> the names the document gives it.
    names: dict[str, tuple[str, ...]]
    # The links taken: (the entity's node, the knowledge item's kind and id).
    links: tuple[tuple[str, str, str], ...]


class Wanted(NamedTuple):
    """What is asked of one document (core.documents.evidence.Asked, those it may hold)."""

    sheet: Sheet
    entities: Sequence[str] = ()
    words: Sequence[str] = ()
    items: Sequence[str] = ()


def sheet_of(name: str, analysis: DocumentAnalysis, links: Any | None) -> Sheet:
    """The sheet of `analysis` and its `links` (core.documents.links.DocumentLinks)."""
    doc = document_node(analysis.project_id, analysis.document_id)
    nodes = {k: str(v) for k, v in entity_nodes(analysis.project_id, doc, analysis, links).items()}
    names: dict[str, tuple[str, ...]] = {}
    for entity in analysis.entities:
        held = names.get(nodes[entity.id], ())
        if entity.name not in held:
            names[nodes[entity.id]] = (*held, entity.name)
    return Sheet(
        document_id=analysis.document_id,
        name=name,
        said=tuple(
            Said(
                kind=s.kind,
                text=s.text,
                term=s.term,
                about=tuple(dict.fromkeys(nodes[e] for e in s.entities)),
                quote=s.evidence.quote,
                segment=s.evidence.segment,
                texts=TEXTS.join(f"{lang}:{text}" for lang, text in shown_texts(s.i18n).items()),
            )
            for s in analysis.statements
        ),
        names=names,
        links=tuple(
            (nodes[link.entity], link.kind, link.item)
            for link in (links.links if links is not None else [])
            if link.status == "accepted" and link.entity in nodes
        ),
    )


def _first(asked: Sequence[str]) -> dict[str, int]:
    """Where each thing asked stands, the first place of one asked twice."""
    return {value: at for at, value in reversed(list(enumerate(asked)))}


def _linked(sheet: Sheet, snapshot: KnowledgeSnapshot, items: Sequence[str]) -> dict[str, int]:
    """The nodes linked to one of `items`, each with the place of the first of them: what
    `kn:linkedTo` holds, a column's table with it (core.documents.rdf._links)."""
    from core.knowledge.rdf import item_iri, table_class

    asked = _first(items)
    found: dict[str, int] = {}
    for node, kind, item in sheet.links if asked else ():
        target = item_iri(snapshot, kind, item)
        if target is None:
            continue
        targets = [str(target)]
        if kind == "column":
            targets.append(str(table_class(snapshot, item.rpartition(".")[0])))
        for at in (asked[t] for t in targets if t in asked):
            found[node] = min(at, found.get(node, at))
    return found


def kept_rows(
    snapshot: KnowledgeSnapshot, wanted: Sequence[Wanted]
) -> list[dict[str, dict[str, str]]]:
    """The rows core.documents.evidence.read_evidence reads, as the graph would give them:
    the statements about the entities asked, defining the words asked, or about an entity
    linked to one of the items asked. `items` are named as `snapshot` names them."""
    found: dict[tuple[str, ...], tuple[int, int, int, int]] = {}
    for at, one in enumerate(wanted):
        sheet = one.sheet
        doc = str(document_node(snapshot.project_id, sheet.document_id))
        entities, words = _first(one.entities), _first(one.words)
        linked = _linked(sheet, snapshot, one.items)
        for index, said in enumerate(sheet.said):
            # (which way it was found, the place of what was asked, the node or word)
            ways = [(0, entities[node], node) for node in said.about if node in entities]
            if said.term and said.term in words:
                ways.append((1, words[said.term], said.term))
            ways += [(2, linked[node], node) for node in said.about if node in linked]
            for way, place, of in ways:
                for label in ("",) if way == 1 else sheet.names.get(of, ("",)):
                    row = (doc, sheet.name, said.kind, said.text, said.quote, str(said.segment))
                    key = (*row, of, label, said.term, said.texts)
                    order = (way, place, at, index)
                    found[key] = min(order, found.get(key, order))
    names = ("doc", "name", "kind", "text", "quote", "segment", "of", "label", "term", "texts")
    ordered = sorted(found, key=lambda k: found[k])
    # A label or a term the graph holds none of is absent from its row.
    return [
        {k: {"value": v} for k, v in zip(names, key, strict=True) if v or k in names[:7]}
        for way in range(3)
        for key in [k for k in ordered if found[k][0] == way][:MOST_ROWS]
    ]
