from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.documents.collection_store import InMemoryCollectionRepository
from application.documents.document_store import InMemoryDocumentFiles, InMemoryDocumentRepository
from application.documents.source_knowledge import SourceKnowledgeStore
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import ExpansionConflict, InMemoryExpansionRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from core.documents.model import (
    ClassProposal,
    Document,
    DocumentAnalysis,
    DocumentEntity,
    DocumentRelation,
    EntityLink,
    Evidence,
    Segment,
)
from core.documents.source_knowledge import build
from core.knowledge.registration import DecisionNeed, classify

TEXT = "Product A supports Feature B."


def data(id="doc", project="p", classes=2):
    evidence = Evidence(segment=0, quote=TEXT, start=0, end=len(TEXT))
    doc = Document(
        id=id,
        project_id=project,
        name="Guide",
        media_type="text/markdown",
        uploaded_by="u",
        uploaded_at=datetime.now(UTC),
        status="analyzed",
        analysis_version=1,
        content_version=1,
        processing_version=1,
        segments=1,
        sha256="original",
    )
    analysis = DocumentAnalysis(
        project_id=project,
        document_id=id,
        version=1,
        content_version=1,
        created_at=datetime.now(UTC),
        model="test",
        prompt_version="test",
        class_proposals=[
            ClassProposal(name=f"concept_{i}", label=f"Concept {i}", evidence=[evidence])
            for i in range(classes)
        ],
        entities=[
            DocumentEntity(id="a", name="Product A", concept="concept_0", mentions=[evidence]),
            DocumentEntity(id="b", name="Feature B", concept="concept_1", mentions=[evidence]),
        ],
        relations=[
            DocumentRelation(
                id="r",
                subject="a",
                object="b",
                predicate="supports",
                label="supports",
                evidence=evidence,
            )
        ],
    )
    return doc, analysis, [Segment(index=0, kind="section", text=TEXT)]


@pytest.fixture
def store():
    return SourceKnowledgeStore(
        InMemoryExpansionRepository(),
        InMemoryDocumentFiles(),
        InMemoryDocumentRepository(),
        InMemoryCollectionRepository(),
        InMemoryKnowledgeRepository(),
    )


def test_two_hundred_grounded_concepts_need_no_cases_and_work_without_canonical_knowledge(store):
    doc, analysis, segments = data(classes=200)
    store.documents.put_new(doc)
    registry = ExpansionRegistry(store.records, InMemoryArtifactStore())
    intake = ExpansionIntake(registry)
    assert intake.document(doc, analysis) == []
    assert store.records.page("p", "CASE#")[0] == []
    assert store.records.page("p", "CANDIDATE#")[0] == []
    store.publish(doc, analysis, segments)
    first = store.page("p")
    assert first["canonical_version"] is None
    assert first["has_usable_knowledge"]
    assert len(first["nodes"]) == 40
    assert first["indexed"]["nodes"] == 202
    assert first["next"]
    ids = {node["id"] for node in first["nodes"]}
    cursor = first["next"]
    while cursor:
        page = store.page("p", cursor)
        assert not ids.intersection(node["id"] for node in page["nodes"])
        ids.update(node["id"] for node in page["nodes"])
        cursor = page["next"]
    assert len(ids) == 202
    assert store.knowledge.active("p") is None
    assert store.records.page("p", "CASE#")[0] == []


def test_repeated_publication_keeps_ids_and_does_not_create_another_manifest(store):
    doc, analysis, segments = data()
    store.documents.put_new(doc)
    store.publish(doc, analysis, segments)
    first = store.page("p")
    store.publish(doc, analysis, segments)
    assert store.page("p") == first
    next_doc = doc.model_copy(update={"analysis_version": 2, "processing_version": 2})
    store.documents.put(next_doc)
    store.publish(next_doc, analysis.model_copy(update={"version": 2}), segments)
    after = store.page("p")
    assert {node["id"] for node in after["nodes"]} == {node["id"] for node in first["nodes"]}
    assert after["indexed"] == first["indexed"]
    assert after["source_revisions"][0]["analysis_version"] == 2


def test_an_incomplete_attempt_cannot_replace_readable_knowledge(store):
    doc, analysis, segments = data()
    store.documents.put_new(doc)
    store.publish(doc, analysis, segments)
    retry = doc.model_copy(
        update={
            "status": "processing",
            "processing_version": 2,
            "content_version": 2,
            "previous_publication": doc.publication(),
        }
    )
    store.documents.put(retry)
    with pytest.raises(ExpansionConflict):
        store.publish(retry, analysis.model_copy(update={"version": 2}), segments)
    assert store.page("p")["source_revisions"][0]["analysis_version"] == 1
    store.documents.put(retry.model_copy(update={"status": "failed"}))
    assert store.page("p")["has_usable_knowledge"]


def test_source_ids_do_not_merge_by_label_and_known_relation_types_do_not_approve_claims(store):
    first = data("first")
    second = data("second")
    a, b = build(*first), build(*second)
    assert not {node.id for node in a.nodes} & {node.id for node in b.nodes}
    assert all(edge.basis == "source" for edge in a.edges)
    second[1].entities[0].link = EntityLink(iri="urn:legacy:global-name", by="document")
    assert not build(*second).nodes[2].canonical_iri
    assert classify(grounded=True).disposition == "source"
    assert classify(grounded=True, observed=True).disposition == "observation"
    assert classify(grounded=True, executable=True).disposition == "observation"
    assert classify(grounded=False).disposition == "quality"
    assert (
        classify(
            grounded=True,
            executable=True,
            need=DecisionNeed(
                question="Which customer definition?",
                reason="An active count changes",
                alternatives=["keep", "change"],
                affected=["metric:customers"],
            ),
        ).disposition
        == "decision"
    )


def test_withdrawal_and_foreign_project_reads_do_not_expose_old_graph_or_evidence(store):
    doc, analysis, segments = data()
    store.documents.put_new(doc)
    store.publish(doc, analysis, segments)
    first = store.page("p")
    node = first["nodes"][0]
    assert store.evidence("p", doc.id, 1, 0, node["id"])["evidence"]
    assert store.page("other")["nodes"] == []
    store.documents.withdraw(doc)
    assert store.page("p")["nodes"] == []
    with pytest.raises(LookupError):
        store.evidence("p", doc.id, 1, 0, node["id"])
    store.remove(doc)
    assert store.page("p")["indexed"]["documents"] == 0


def test_invalid_quotes_and_broken_endpoints_are_quality_information_not_invented_relations():
    doc, analysis, segments = data()
    analysis.entities[0].mentions[0] = Evidence(segment=0, quote="invented", start=0, end=8)
    graph = build(doc, analysis, segments)
    assert all(node.label != "Product A" for node in graph.nodes)
    assert graph.edges == []
    assert graph.issues


def test_source_ids_are_isolated_even_when_projects_reuse_a_document_id():
    first = build(*data(project="first"))
    second = build(*data(project="second"))
    assert not {node.id for node in first.nodes} & {node.id for node in second.nodes}


def test_concurrent_first_publications_do_not_lose_sources(store):
    from concurrent.futures import ThreadPoolExecutor

    sources = [data(f"doc-{i}") for i in range(16)]
    for doc, _, _ in sources:
        store.documents.put_new(doc)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda source: store.publish(*source), sources))
    assert store.page("p")["indexed"]["documents"] == 16
    assert store.records.page("p", "CASE#")[0] == []


def test_partial_collection_is_usable_and_cancelled_replacement_restores_previous_manifest(store):
    from application.documents.collection_store import (
        Collection,
        CollectionImport,
        VisibleDocuments,
    )
    from core.documents.model import DocumentSource

    doc, analysis, segments = data()
    doc.source = DocumentSource(collection_id="c", import_id="first", path="guide.md")
    head = store.collections.put(
        Collection(
            id="c",
            project_id="p",
            name="Website",
            created_by="u",
            created_at=doc.uploaded_at,
            pending_import="first",
        ),
        None,
    )
    first = store.collections.put_import(
        CollectionImport(
            id="first",
            collection_id="c",
            project_id="p",
            created_by="u",
            created_at=doc.uploaded_at,
            phase="analyzing",
        ),
        None,
    )
    store.documents.put_new(doc)
    store.publish(doc, analysis, segments)
    assert store.page("p")["has_usable_knowledge"]
    assert VisibleDocuments(store.documents, store.collections).get("p", doc.id)
    head = store.collections.put(
        head.model_copy(
            update={
                "document_ids": [doc.id],
                "active_import": "first",
                "pending_import": "next",
            }
        ),
        head.version,
    )
    next_import = store.collections.put_import(
        first.model_copy(update={"id": "next", "version": 0}), None
    )
    newer, newer_analysis, _ = data("new")
    newer.source = doc.source.model_copy(update={"import_id": "next"})
    store.documents.put_new(newer)
    store.publish(newer, newer_analysis, segments)
    assert store.page("p")["source_revisions"][0]["document_id"] == "new"
    store.collections.put_import(
        next_import.model_copy(update={"phase": "cancelled"}), next_import.version
    )
    store.reconcile_collection("p", "c")
    restored = store.page("p")
    assert restored["source_revisions"][0]["document_id"] == doc.id
    assert restored["indexed"]["documents"] == 1


def test_legacy_rejection_cannot_be_bypassed_by_reanalysis(store):
    from core.knowledge.edit import ConceptAdd

    doc, analysis, segments = data()
    store.documents.put_new(doc)
    registry = ExpansionRegistry(store.records, InMemoryArtifactStore())
    candidate = registry.observe(
        "p",
        ConceptAdd(name="product", label="Product", source="document:doc"),
        source_kind="document",
        source_id="doc",
        content_version="1",
        locator="concept",
        extractor="old",
        run_id="old",
        knowledge_version=0,
        references=[],
    )
    row = registry.records.get("p", "CANDIDATE#" + candidate.id)
    registry.records.transact(
        "p",
        {row.key: row.revision},
        {
            row.key: {**row.data, "status": "rejected"},
        },
    )
    store.publish(doc, analysis, segments)
    assert store.page("p")["nodes"] == []
    assert store.blocked(doc)
    assert registry.candidate("p", candidate.id).status == "rejected"


def test_graph_cursor_survives_other_publications_and_meta_contention(store, monkeypatch):
    from application.documents import source_knowledge

    doc, analysis, segments = data(classes=100)
    store.documents.put_new(doc)
    store.publish(doc, analysis, segments)
    first = store.page("p")
    assert first["next"]
    delays = []
    monkeypatch.setattr(source_knowledge.time, "sleep", delays.append)
    original = store.records.transact
    attempts = 0

    def contended(project, expected, puts, deletes=None):
        nonlocal attempts
        attempts += 1
        if attempts <= 3:
            raise ExpansionConflict("another writer updated the counter")
        return original(project, expected, puts, deletes)

    monkeypatch.setattr(store.records, "transact", contended)
    other = data("other")
    store.documents.put_new(other[0])
    store.publish(*other)
    assert len(delays) == 3 and all(0 < delay <= 0.25 for delay in delays)
    following = store.page("p", first["next"])
    assert following["source_revisions"][0]["document_id"] == doc.id
    assert not {n["id"] for n in first["nodes"]} & {n["id"] for n in following["nodes"]}


def test_cursor_rejects_changed_selected_publication_but_not_counter_updates(store):
    doc, analysis, segments = data(classes=100)
    store.documents.put_new(doc)
    store.publish(doc, analysis, segments)
    first = store.page("p")
    doc.analysis_version = analysis.version = 2
    store.documents.put(doc)
    store.publish(doc, analysis, segments)
    with pytest.raises(ExpansionConflict, match="publication changed"):
        store.page("p", first["next"])


def test_a_named_things_name_in_another_language_is_its_nodes_form_beside_its_own():
    """2026-12-01, a choice of the user's: 매출 on an English screen reads "Revenue (매출)";
    the name the document wrote stays the node's own."""
    from core.knowledge.model import TextForm

    doc, analysis, segments = data()
    analysis = analysis.model_copy(
        update={
            "document_texts": {
                "entity/a/name": {
                    "en": TextForm(description="Product Alpha", basis="b", origin="generated")
                },
            }
        }
    )
    nodes = {n.label: n for n in build(doc, analysis, segments).nodes}
    assert nodes["Product A"].i18n["en"].label == "Product Alpha"
    assert nodes["Feature B"].i18n == {}
    # A type keeps its own forms as before.
    assert nodes["Concept 0"].kind == "concept"
