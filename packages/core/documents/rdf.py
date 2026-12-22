"""A document's analysis as RDF: its own named graph, beside the knowledge's.

Entities are the ontology's instances (the database's IRI when resolved to one),
typed by their concept. Each mention, relation and statement points at the segment
and the words it rests on. Unknown concepts and relation types use document-scoped IRIs.
The compatibility status records whether a relation type is known, not whether the
individual assertion has been verified; source assertions remain usable independently.

The summary's and each statement's words in the project's other languages, prepared with
the analysis (core.documents.texts), are `kn:shownText` literals tagged by language: the
base words stay the one `rdfs:comment` every reader reads, a reader of the stored texts
picks its language's beside it (core.documents.evidence).
"""

from typing import TYPE_CHECKING
from urllib.parse import quote

from rdflib import RDF, RDFS, BNode, Graph, Literal, Namespace, URIRef
from rdflib.namespace import SKOS, XSD

from core.documents.model import Document, DocumentAnalysis, Evidence
from core.documents.texts import shown_texts
from core.knowledge.rdf import KN, concept_iri, relation_type_property

PROV = Namespace("http://www.w3.org/ns/prov#")

if TYPE_CHECKING:
    from core.documents.links import DocumentLinks
    from core.knowledge.model import KnowledgeSnapshot


def document_node(project_id: str, document_id: str) -> URIRef:
    return URIRef(f"urn:knoria:{project_id}:document/{quote(document_id, safe='-_')}")


def entity_nodes(
    project: str, doc: URIRef, analysis: DocumentAnalysis, links: DocumentLinks | None
) -> dict[str, URIRef]:
    """Each entity's node: the instance of the ontology it resolved to, else the row its
    judged kind's lookup found it to be, else one of its document's own."""
    found = {}
    for entity in analysis.entities:
        # Legacy "document" links used names across documents. Only explicit
        # key/code/term resolution is a mapping beyond this source's boundary.
        found_row = (links.instances.get(entity.id) or [""])[0] if links is not None else ""
        found[entity.id] = (
            URIRef(entity.link.iri)
            if entity.link.iri
            and entity.link.by in {"key", "code", "term"}
            and not entity.link.model_read
            and entity.link.iri.startswith(f"urn:knoria:{project}:")
            # The row its judged kind's lookup found it to be (core.documents.links).
            else URIRef(found_row)
            if found_row.startswith(f"urn:knoria:{project}:")
            else URIRef(f"{doc}/entity/{entity.id}")
        )
    return found


def document_graph(
    document: Document,
    analysis: DocumentAnalysis,
    approved: set[str],
    language: str = "ko",
    links: DocumentLinks | None = None,
    snapshot: KnowledgeSnapshot | None = None,
) -> Graph:
    """`approved`: relation type names the knowledge holds, to mark the others proposed.
    `links` (judged on `snapshot`): each entity's link to a knowledge item, the item's own
    IRI in the knowledge's graph, so the document's and the knowledge's graphs are one."""
    project = analysis.project_id
    doc = document_node(project, document.id)

    g = Graph()
    g.bind("kn", KN)
    g.bind("skos", SKOS)
    g.bind("prov", PROV)
    g.add((doc, RDF.type, KN.Document))
    g.add((doc, RDFS.label, Literal(document.name)))
    g.add((doc, KN.mediaType, Literal(document.media_type)))
    g.add((doc, KN.analysisVersion, Literal(analysis.version, datatype=XSD.integer)))
    g.add((doc, PROV.generatedAtTime, Literal(analysis.created_at)))
    g.add((doc, KN.model, Literal(analysis.model)))
    if analysis.summary:
        g.add((doc, RDFS.comment, Literal(analysis.summary, lang=language)))
        for lang, text in shown_texts(analysis.summary_i18n).items():
            if lang != language:
                g.add((doc, KN.shownText, Literal(text, lang=lang)))

    segments: set[int] = set()

    def evidence(node, e: Evidence) -> None:
        segment = URIRef(f"{doc}/segment/{e.segment}")
        segments.add(e.segment)
        at = BNode()
        g.add((node, KN.evidence, at))
        g.add((at, KN.segment, segment))
        g.add((at, KN.quote, Literal(e.quote)))
        g.add((at, KN.start, Literal(e.start, datatype=XSD.integer)))
        g.add((at, KN.end, Literal(e.end, datatype=XSD.integer)))

    iri = entity_nodes(project, doc, analysis, links)
    for entity in analysis.entities:
        node = iri[entity.id]
        concept = (
            URIRef(f"{doc}/concept/{quote(entity.concept, safe='-_')}")
            if entity.proposed_concept
            else concept_iri(project, entity.concept)
        )
        g.add((node, RDF.type, concept))
        g.add((node, RDFS.label, Literal(entity.name)))
        for alias in entity.aliases:
            g.add((node, SKOS.altLabel, Literal(alias)))
        g.add((node, KN.resolvedBy, Literal(entity.link.by)))
        for candidate in entity.link.candidates:
            g.add((node, KN.maybeSameAs, URIRef(candidate)))
        mention = URIRef(f"{doc}/mention/{entity.id}")
        g.add((mention, RDF.type, KN.Mention))
        g.add((mention, KN.mentions, node))
        g.add((mention, KN.inDocument, doc))
        for e in entity.mentions:
            evidence(mention, e)
        for attribute in entity.attributes:
            at = BNode()
            g.add((node, KN.attribute, at))
            g.add((at, RDFS.label, Literal(attribute.name, lang=language)))
            g.add((at, RDF.value, Literal(attribute.value)))
            g.add((at, KN.inDocument, doc))
            evidence(at, attribute.evidence)
    for relation in analysis.relations:
        predicate = (
            URIRef(f"{doc}/relation/{quote(relation.predicate, safe='-_')}")
            if relation.proposed_predicate
            else relation_type_property(project, relation.predicate)
        )
        subject, target = iri[relation.subject], iri[relation.object]
        g.add((subject, predicate, target))
        claim = URIRef(f"{doc}/assertion/{relation.id}")
        g.add((claim, RDF.type, RDF.Statement))
        g.add((claim, RDF.subject, subject))
        g.add((claim, RDF.predicate, predicate))
        g.add((claim, RDF.object, target))
        g.add((claim, KN.inDocument, doc))
        status = "approved" if relation.predicate in approved else "proposed"
        g.add((claim, KN.status, Literal(status)))
        g.add((claim, KN.evidenceKind, Literal("source")))
        g.add((claim, KN.relationTypeKnown, Literal(relation.predicate in approved)))
        evidence(claim, relation.evidence)
    for statement in analysis.statements:
        node = URIRef(f"{doc}/statement/{statement.id}")
        g.add((node, RDF.type, KN.Statement))
        g.add((node, KN.kind, Literal(statement.kind)))
        g.add((node, RDFS.comment, Literal(statement.text, lang=language)))
        for lang, text in shown_texts(statement.i18n).items():
            if lang != language:
                g.add((node, KN.shownText, Literal(text, lang=lang)))
        if statement.term:
            g.add((node, KN["term"], Literal(statement.term)))
        for entity_id in statement.entities:
            g.add((node, KN.about, iri[entity_id]))
        g.add((node, KN.inDocument, doc))
        evidence(node, statement.evidence)
    if links is not None and snapshot is not None:
        _links(g, snapshot, iri, links)
    for index in sorted(segments):
        segment = URIRef(f"{doc}/segment/{index}")
        g.add((segment, RDF.type, KN.Segment))
        g.add((segment, KN.inDocument, doc))
        g.add((segment, KN["index"], Literal(index, datatype=XSD.integer)))
    return g


# A link's relation as SKOS says it: the same thing, a narrower kind of the item (or one
# of its instances), or one the item is about.
_MATCH = {"same": SKOS.exactMatch, "kind_of": SKOS.broadMatch, "related": SKOS.relatedMatch}


def _links(g: Graph, snapshot: KnowledgeSnapshot, iri: dict, links: DocumentLinks) -> None:
    """Each accepted link as its SKOS match from the entity to the item; every link, taken
    or proposed, as a `kn:link` node saying how sure and why (a reader of proposals sees
    them, one of matches reads the taken alone)."""
    from core.knowledge.rdf import item_iri

    for link in links.links:
        entity = iri.get(link.entity)
        target = item_iri(snapshot, link.kind, link.item)
        if entity is None or target is None:
            continue
        if link.status == "accepted":
            g.add((entity, _MATCH[link.relation], target))
            # The link taken as one plain triple (and a column's table too): what an
            # answer's read follows in one indexed step, never through the link's node.
            g.add((entity, KN.linkedTo, target))
            if link.kind == "column":
                from core.knowledge.rdf import table_class

                g.add((entity, KN.linkedTo, table_class(snapshot, link.item.rpartition(".")[0])))
        node = BNode()
        g.add((entity, KN.link, node))
        g.add((node, KN.target, target))
        if link.kind == "column":
            # A column's table too: what a question's tables are read by (graph rules).
            from core.knowledge.rdf import table_class

            g.add((node, KN.targetTable, table_class(snapshot, link.item.rpartition(".")[0])))
        g.add((node, KN.relation, Literal(link.relation)))
        g.add((node, KN.status, Literal(link.status)))
        g.add((node, KN.confidence, Literal(round(link.confidence, 3), datatype=XSD.decimal)))
        g.add((node, KN.decidedBy, Literal(f"{links.model} {links.prompt_version}")))
        if link.why:
            g.add((node, RDFS.comment, Literal(link.why)))
