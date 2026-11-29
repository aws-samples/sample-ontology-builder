"""The SHACL shapes the project's whole graph is held to: the knowledge's ontology and the
documents' graphs linked to it, one data graph, validated (application.knowledge.
graph_quality). Each shape says one way the graph can be wrong as it grows:

- `ConceptLabels`: a concept (owl:Class) has its label in the knowledge's base language
  and in each other language the project is offered in (the knowledge translation's gap).
- `ConceptHierarchy`: no concept is a kind of itself through its broader ones
  (rdfs:subClassOf+), the hierarchy edits refuse it, a stored graph is checked.
- `LinkTargets`: what a document entity is linked to (kn:linkedTo) is a node the
  knowledge's graph holds: a concept, a table, a column, a term or a metric. A link
  judged on a version since changed (a column removed, a concept merged) points at
  nothing: the document is linked again (knoria_ops links-backfill).
- `StatementEvidence`: a document's statement rests on a quote of its own (kn:evidence)
  and says which document it is of.
"""

from rdflib import RDF, RDFS, BNode, Graph, Literal, Namespace, URIRef
from rdflib.collection import Collection
from rdflib.namespace import OWL, SKOS, XSD

from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.rdf import KN

SH = Namespace("http://www.w3.org/ns/shacl#")
SHAPES = Namespace("urn:knoria:shapes#")


def quality_shapes(snapshot: KnowledgeSnapshot, languages: list[str]) -> Graph:
    """The shapes for `snapshot`'s project, its labels asked in `languages` (base first)."""
    g = Graph()
    g.bind("sh", SH)
    g.bind("kn", KN)

    labels = SHAPES.ConceptLabels
    g.add((labels, RDF.type, SH.NodeShape))
    g.add((labels, SH.targetClass, OWL.Class))
    for lang in dict.fromkeys(languages):
        _sparql(
            g,
            labels,
            f"개념에 {lang} 이름이 없습니다",
            "SELECT $this WHERE { FILTER NOT EXISTS { $this <"
            + str(SKOS.prefLabel)
            + '> ?label . FILTER(LANG(?label) = "'
            + lang
            + '") } }',
        )

    hierarchy = SHAPES.ConceptHierarchy
    g.add((hierarchy, RDF.type, SH.NodeShape))
    g.add((hierarchy, SH.targetClass, OWL.Class))
    _sparql(
        g,
        hierarchy,
        "개념이 상위 개념을 따라 자기 자신으로 돌아옵니다",
        "SELECT $this WHERE { $this <" + str(RDFS.subClassOf) + ">+ $this }",
    )

    targets = SHAPES.LinkTargets
    g.add((targets, RDF.type, SH.NodeShape))
    g.add((targets, SH.targetObjectsOf, KN.linkedTo))
    kinds = [OWL.Class, RDFS.Class, RDF.Property, KN.Term, KN.Metric]
    options = []
    for kind in kinds:
        option = BNode()
        g.add((option, SH["class"], kind))
        options.append(option)
    listed = BNode()
    Collection(g, listed, options)
    g.add((targets, SH["or"], listed))
    g.add(
        (targets, SH.message, Literal("문서 개체가 지식에 없는 항목에 연결돼 있습니다", lang="ko"))
    )

    statements = SHAPES.StatementEvidence
    g.add((statements, RDF.type, SH.NodeShape))
    g.add((statements, SH.targetClass, KN.Statement))
    for path, message in (
        (KN.evidence, "진술에 원문 근거가 없습니다"),
        (KN.inDocument, "진술이 어느 문서의 것인지 말하지 않습니다"),
    ):
        prop = BNode()
        g.add((statements, SH.property, prop))
        g.add((prop, SH.path, path))
        g.add((prop, SH.minCount, Literal(1, datatype=XSD.integer)))
        g.add((prop, SH.message, Literal(message, lang="ko")))
    return g


def _sparql(g: Graph, shape: URIRef, message: str, select: str) -> None:
    constraint = BNode()
    g.add((shape, SH.sparql, constraint))
    g.add((constraint, SH.message, Literal(message, lang="ko")))
    g.add((constraint, SH.select, Literal(select)))
