"""The project's whole graph validated against its quality shapes (core.knowledge.
quality_shapes): the active knowledge's ontology and every analyzed document's graph,
links included, as one data graph, checked by a SHACL engine (pyshacl), the report kept
beside the knowledge version it is of (`report_key`) for its people and the operator.
Nothing is changed by it: what it finds is said, and fixed where it belongs (a document
linked again, a language filled, a hierarchy edited)."""

from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel
from rdflib import Graph
from rdflib.namespace import RDF

from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.quality_shapes import SH, quality_shapes
from core.knowledge.rdf import ontology_graph

# The focus nodes a report keeps of each shape, as examples.
EXAMPLES = 8


class ShapeFindings(BaseModel):
    shape: str
    count: int
    message: str = ""
    examples: list[str] = []


class GraphQuality(BaseModel):
    project_id: str
    knowledge_version: int
    checked_at: datetime
    documents: int
    triples: int
    conforms: bool
    findings: list[ShapeFindings] = []


def report_key(project_id: str, version: int) -> str:
    return f"projects/{project_id}/knowledge/quality/v{version:04d}.json"


def validated(
    snapshot: KnowledgeSnapshot, languages: list[str], document_graphs: Iterable[str]
) -> GraphQuality:
    """The report of `snapshot`'s ontology and the documents' graphs (Turtle) together."""
    from pyshacl import validate

    data = ontology_graph(snapshot)
    documents = 0
    for turtle in document_graphs:
        data.parse(data=turtle, format="turtle")
        documents += 1
    shapes = quality_shapes(snapshot, languages)
    conforms, report, _ = validate(
        data,
        shacl_graph=shapes,
        advanced=True,
        inference="none",
        allow_warnings=True,
    )
    return GraphQuality(
        project_id=snapshot.project_id,
        knowledge_version=snapshot.version,
        checked_at=datetime.now(UTC),
        documents=documents,
        triples=len(data),
        conforms=bool(conforms),
        findings=_findings(report, shapes),
    )


def _findings(report: Graph, shapes: Graph) -> list[ShapeFindings]:
    by_shape: Counter[str] = Counter()
    messages: dict[str, str] = {}
    examples: dict[str, list[str]] = {}
    for result in report.subjects(RDF.type, SH.ValidationResult):
        source = report.value(result, SH.sourceShape)
        # A property shape is a blank node: the node shape holding it names it.
        holder = shapes.value(None, SH.property, source) if source is not None else None
        name = str(holder or source or "").rsplit("#", 1)[-1]
        by_shape[name] += 1
        message = report.value(result, SH.resultMessage)
        if message is not None:
            messages.setdefault(name, str(message))
        focus = str(report.value(result, SH.focusNode) or "")
        found = examples.setdefault(name, [])
        if focus and focus not in found and len(found) < EXAMPLES:
            found.append(focus)
    return [
        ShapeFindings(shape=name, count=n, message=messages.get(name, ""), examples=examples[name])
        for name, n in by_shape.most_common()
    ]


def summary(found: GraphQuality) -> dict[str, Any]:
    return {
        "conforms": found.conforms,
        "documents": found.documents,
        "triples": found.triples,
        "findings": {f.shape: f.count for f in found.findings},
    }
