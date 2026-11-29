from datetime import UTC, datetime

from core.documents.model import DocumentAnalysis, Segment
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    ConceptBinding,
    KnowledgeSnapshot,
    TableKnowledge,
    TextForm,
)
from core.project_graph.connections import connections
from core.project_graph.model import graph_id
from core.project_graph.projection import snapshot_projection
from core.project_graph.structure import structured
from core.project_graph.view import authorized, search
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


def test_translated_names_and_aliases_are_searchable_only_with_their_data_dependencies():
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="crm.customers",
                source_id="crm",
                database="crm",
                name="customers",
                columns=[ColumnKnowledge(name="id", type="string")],
            )
        ],
        joins=[],
        code_domains=[],
        metrics=[],
        concepts=[
            Concept(
                name="customer",
                label="고객",
                identifiers=["crm.customers.id"],
                bindings=[ConceptBinding(table="crm.customers", columns=["id"], identity=True)],
                i18n={
                    "en": TextForm(
                        label="Purchaser",
                        synonyms=["Account owner"],
                        description="Registered purchasing account",
                        origin="edited",
                        basis="reviewed",
                    )
                },
            )
        ],
    )
    projection = snapshot_projection(snapshot)
    permitted = authorized([projection], lambda _: True, project="p")
    expected = [graph_id("p", "concept", "customer")]
    for query in ("고객", "Purchaser", "Account owner", "Registered purchasing"):
        assert search(permitted, query) == expected
    restricted = authorized([projection], lambda p: p.kind != "database", project="p")
    for query in ("Purchaser", "Account owner"):
        assert search(restricted, query) == []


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


def test_a_key_the_publish_found_in_the_data_ties_the_entity_to_its_row():
    """A key no catalog lists (identity keys rarely are) but the publish's lookup found in
    the data stays the entity's identity under the concept's rule now; one under another
    rule, or the model's own words, does not."""
    from core.documents.model import (
        Document,
        DocumentEntity,
        EntityLink,
        Evidence,
    )
    from core.knowledge.concepts import entity_iri
    from core.project_graph.projection import source_projection

    text = "단말 R58N 은 KFM에 등록되어 있다."
    segment = Segment(index=0, kind="section", text=text)
    mention = Evidence(segment=0, start=3, end=7, quote="R58N")
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="kfm.devices",
                source_id="kfm",
                database="kfm",
                name="devices",
                columns=[ColumnKnowledge(name="serial", type="string")],
            )
        ],
        joins=[],
        code_domains=[],
        metrics=[],
        concepts=[
            Concept(
                name="device",
                label="단말",
                identifiers=["kfm.devices.serial"],
                bindings=[
                    ConceptBinding(
                        table="kfm.devices", columns=["serial"], identity=True, aligned=True
                    )
                ],
            )
        ],
    )
    row = entity_iri("p", "device", ["R58N"])

    def tied(found: EntityLink) -> list[str]:
        entity = DocumentEntity(
            id="e1", name="R58N", concept="device", mentions=[mention], link=found
        )
        analysis = DocumentAnalysis(
            project_id="p",
            document_id="memo",
            version=1,
            created_at=datetime.now(UTC),
            model="stored",
            prompt_version="stored",
            entities=[entity],
        )
        document = Document(
            id="memo",
            project_id="p",
            name="memo.md",
            media_type="text/markdown",
            uploaded_by="u",
            uploaded_at=datetime.now(UTC),
            analysis_version=1,
        )
        graph = source_projection(document, analysis, [segment])
        linked = connections(graph, snapshot, analysis)
        return [e.object for e in linked.links if e.kind == "entity_identity"]

    assert tied(EntityLink(iri=row, by="key", reason="kfm.devices.serial R58N")) == [
        graph_id("p", "entity", row)
    ]
    # Read by the model, or under a rule the concept no longer has: no identity.
    assert tied(EntityLink(iri=row, by="key", model_read=True)) == []
    other = entity_iri("p", "device", ["R58N"], scope="old")
    assert tied(EntityLink(iri=other, by="key")) == []


def test_a_judged_link_ties_the_entity_to_the_knowledge_item_it_is_or_is_about():
    """A link taken is a confirmed correspondence; a sure `related` one is a candidate; an
    unsure one, or one to an item the knowledge no longer holds, is no edge."""
    from core.documents.links import DocumentLinks
    from core.documents.model import Document, DocumentEntity, Evidence
    from core.project_graph.projection import source_projection

    text = "구매오더는 공급사 신용등급에 따라 재무 검토를 받는다."
    segment = Segment(index=0, kind="section", text=text)
    mention = Evidence(segment=0, start=0, end=4, quote="구매오더")
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=2,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="pu.vendor",
                source_id="pu",
                database="pu",
                name="vendor",
                columns=[ColumnKnowledge(name="credit_rating", type="int")],
            )
        ],
        joins=[],
        code_domains=[],
        metrics=[],
        concepts=[
            Concept(
                name="purchase_order", label="구매 주문", identifiers=["pu.vendor.credit_rating"]
            )
        ],
    )
    entities = [
        DocumentEntity(id=f"e{n}", name=name, concept="doc_term", mentions=[mention])
        for n, name in enumerate(["구매오더", "신용등급", "재무 검토", "공급사"])
    ]
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="policy",
        version=1,
        created_at=datetime.now(UTC),
        model="m",
        prompt_version="v",
        entities=entities,
    )
    document = Document(
        id="policy",
        project_id="p",
        name="policy.pdf",
        media_type="application/pdf",
        uploaded_by="u",
        uploaded_at=datetime.now(UTC),
        analysis_version=1,
    )
    judged = DocumentLinks(
        project_id="p",
        document_id="policy",
        analysis_version=1,
        knowledge_version=2,
        model="m",
        created_at=datetime.now(UTC),
        links=[
            {
                "entity": "e0",
                "kind": "concept",
                "item": "purchase_order",
                "relation": "same",
                "confidence": 0.93,
                "status": "accepted",
            },
            {
                "entity": "e1",
                "kind": "column",
                "item": "pu.vendor.credit_rating",
                "relation": "related",
                "confidence": 0.8,
                "status": "proposed",
            },
            {
                "entity": "e2",
                "kind": "table",
                "item": "pu.vendor",
                "relation": "related",
                "confidence": 0.4,
                "status": "proposed",
            },
            {
                "entity": "e3",
                "kind": "concept",
                "item": "gone",
                "relation": "same",
                "confidence": 0.95,
                "status": "accepted",
            },
        ],
    )
    graph = source_projection(document, analysis, [segment])
    linked = connections(graph, snapshot, analysis, judged=judged)
    said = {(e.object, e.kind, e.judgment) for e in linked.links if e.basis.startswith("judged-")}
    assert said == {
        (graph_id("p", "concept", "purchase_order"), "concept_correspondence", "confirmed"),
        (graph_id("p", "column", ["pu.vendor", "credit_rating"]), "explains", "candidate"),
    }
