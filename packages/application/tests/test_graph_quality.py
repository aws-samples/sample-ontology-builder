"""The project's whole graph held to its quality shapes: a link to an item the knowledge
no longer holds, a concept without its label in a project language and a statement with
no evidence are each found; a sound graph conforms."""

from datetime import UTC, datetime

from application.knowledge.graph_quality import validated
from core.documents.links import DocumentLinks
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentEntity,
    DocumentStatement,
    Evidence,
)
from core.documents.rdf import document_graph
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    KnowledgeSnapshot,
    TableKnowledge,
    TextForm,
)

MENTION = Evidence(segment=0, start=0, end=4, quote="신용등급")


def knowledge(**update):
    base = KnowledgeSnapshot(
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
                name="vendor",
                label="공급사",
                i18n={"en": TextForm(label="Vendor", origin="generated", basis="b")},
            )
        ],
    )
    return base.model_copy(update=update)


def graph(snapshot, item="pu.vendor.credit_rating"):
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="d",
        version=1,
        created_at=datetime.now(UTC),
        model="m",
        prompt_version="v",
        entities=[DocumentEntity(id="e1", name="신용등급", concept="term", mentions=[MENTION])],
        statements=[
            DocumentStatement(
                id="s1", kind="rule", text="4등급은 검토", entities=["e1"], evidence=MENTION
            )
        ],
    )
    links = DocumentLinks(
        project_id="p",
        document_id="d",
        analysis_version=1,
        knowledge_version=2,
        model="m",
        created_at=datetime.now(UTC),
        links=[
            {
                "entity": "e1",
                "kind": "column",
                "item": item,
                "relation": "same",
                "confidence": 0.95,
                "status": "accepted",
            }
        ],
    )
    document = Document(
        id="d",
        project_id="p",
        name="d.pdf",
        media_type="application/pdf",
        uploaded_by="u",
        uploaded_at=datetime.now(UTC),
    )
    judged_on = knowledge()
    return document_graph(document, analysis, set(), links=links, snapshot=judged_on).serialize(
        format="turtle"
    )


def test_a_sound_graph_conforms():
    found = validated(knowledge(), ["ko", "en"], [graph(knowledge())])
    assert found.conforms and found.findings == [] and found.documents == 1


def test_a_stale_link_and_a_missing_label_are_each_found():
    # The column was removed since the document was linked; Japanese is now offered.
    changed = knowledge(
        tables=[
            TableKnowledge(id="pu.vendor", source_id="pu", database="pu", name="vendor", columns=[])
        ]
    )
    found = validated(changed, ["ko", "en", "ja"], [graph(knowledge())])
    shapes = {f.shape: f for f in found.findings}
    assert not found.conforms
    assert shapes["LinkTargets"].count == 1
    assert shapes["ConceptLabels"].examples == ["urn:knoria:p:concept/vendor"]


def test_a_project_is_checked_with_its_analyzed_documents_graphs_and_summarized():
    from application.documents.document_pipeline import graph_key
    from application.knowledge.graph_quality import project_quality, summarized
    from application.knowledge.knowledge_store import KnowledgeVersion

    def doc(id, status, version):
        return Document(
            id=id,
            project_id="p",
            name=f"{id}.pdf",
            media_type="application/pdf",
            uploaded_by="u",
            uploaded_at=datetime.now(UTC),
            status=status,
            analysis_version=version,
        )

    analyzed, pending, unread = (
        doc("d", "analyzed", 1),
        doc("x", "processing", None),
        doc("y", "analyzed", 3),
    )
    files = {graph_key(analyzed, 1): graph(knowledge())}

    def read(key):
        return files[key]  # an unread graph (y's) is a KeyError: left out, not fatal

    found = project_quality(knowledge(), ["ko", "ja"], [analyzed, pending, unread], read)
    summary = summarized(found)
    assert summary.documents == 1 and not summary.conforms
    assert summary.findings == {"ConceptLabels": 1}
    # Kept on the version's record, and read back by a release that knows it.
    record = KnowledgeVersion(
        project_id="p",
        version=2,
        created_at=datetime.now(UTC),
        origin="o",
        applied="automatic",
        snapshot_key="s",
        ontology_key="o",
        mapping_key="m",
        tables=1,
        joins=0,
        metrics=0,
        valid_metrics=0,
        graph_quality=summary,
    )
    again = KnowledgeVersion.model_validate_json(record.model_dump_json())
    assert again.graph_quality == summary
    assert "graph_quality" not in record.model_copy(update={"graph_quality": None}).model_dump()
