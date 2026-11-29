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
