from datetime import UTC, datetime

from core.documents.model import DocumentAnalysis, Segment
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.project_graph.connections import connections
from core.project_graph.model import graph_id
from core.project_graph.structure import structured
from core.source_context.model import (
    Binding,
    Citation,
    Claim,
    Collection,
    Material,
    MaterialRef,
    Target,
)
from packages.core.tests.test_project_graph_structure import document_graph, sheet


def test_shared_paragraph_does_not_make_distinct_column_declarations_interchangeable():
    text = "Customer fields: billing_id and shipping_id."
    segment = Segment(index=0, kind="section", text=text)
    citation = Citation(
        document_id="spec", analysis_version=1, segment=0, start=0, end=len(text), quote=text
    )
    collection = Collection(id="customers", name="customers")
    claims = [
        Claim(id=name, collection=collection.id, physical_name=name, path=[name], citation=citation)
        for name in ("billing_id", "shipping_id")
    ]
    material = Material(
        ref=MaterialRef(document_id="spec", purpose="schema", analysis_version=1),
        collections=[collection],
        claims=claims,
    )
    graph = structured(document_graph([segment]), [segment], (material,))
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="db.customers",
                source_id="db",
                database="db",
                name="customers",
                columns=[ColumnKnowledge(name=c.physical_name, type="string") for c in claims],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    bindings = [
        Binding(
            id=c.id,
            material="material",
            claim=c,
            collection=collection,
            status="exact",
            accepted=True,
            targets=[Target(dataset="dataset", table="db.customers", column=c.physical_name)],
        )
        for c in claims
    ]
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="spec",
        version=1,
        created_at=datetime.now(UTC),
        model="stored",
        prompt_version="stored",
    )
    linked = connections(graph, snapshot, analysis, bindings=bindings)
    names = {n.id: n.label for n in graph.nodes}
    assert {
        (names[e.subject], e.object) for e in linked.links if e.kind == "structure_correspondence"
    } == {
        (c.physical_name, graph_id("p", "column", ["db.customers", c.physical_name]))
        for c in claims
    }


def test_versioned_codes_and_conflicting_same_scope_definitions_are_all_preserved():
    segments = [
        sheet(
            0,
            [
                ["Code", "Description", "Version", "Product"],
                ["A", "Active", "v1", "One"],
                ["A", "Archived", "v2", "One"],
                ["A", "Available", "v1", "One"],
                ["A", "Active", "v1", "Two"],
            ],
        )
    ]
    graph = structured(document_graph(segments), segments)
    values = [n for n in graph.nodes if n.kind == "code_value"]
    assert len(values) == 4
    assert {(n.scope.version, n.scope.product, n.description) for n in values} == {
        ("v1", "One", "Active"),
        ("v2", "One", "Archived"),
        ("v1", "One", "Available"),
        ("v1", "Two", "Active"),
    }
