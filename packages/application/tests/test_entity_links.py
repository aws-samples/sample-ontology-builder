"""A document's entities linked to the knowledge: judged among the knowledge index's
nearest items, taken when sure, proposed otherwise, written into the document's graph with
the knowledge items' own IRIs."""

from datetime import UTC, datetime

from rdflib import URIRef
from rdflib.namespace import SKOS

from application.documents.entity_links import link_analysis
from core.documents.links import TOOL, Candidate, DocumentLinks, Entity, judge
from core.documents.model import Document, DocumentAnalysis, DocumentEntity, Evidence
from core.documents.rdf import document_graph
from core.knowledge.model import ColumnKnowledge, Concept, KnowledgeSnapshot, TableKnowledge
from core.knowledge.rdf import column_property, concept_class

SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=3,
    created_at=datetime.now(UTC),
    analysis_runs=[],
    tables=[
        TableKnowledge(
            id="jai.devices",
            source_id="jai",
            database="jai",
            name="devices",
            columns=[ColumnKnowledge(name="imeiHashes", type="string")],
        )
    ],
    joins=[],
    code_domains=[],
    metrics=[],
    concepts=[Concept(name="license", label="라이선스")],
)
MENTION = Evidence(segment=0, start=0, end=10, quote="imeiHashes")


def answered(*entities):
    def converse(**_request):
        said = {"entities": [{"ref": ref, "links": links} for ref, links in entities]}
        return {"output": {"message": {"content": [{"toolUse": {"name": TOOL, "input": said}}]}}}

    return converse


def entity(ref, *candidates):
    return Entity(ref=ref, name=ref, candidates=list(candidates))


COLUMN = Candidate(kind="column", id="jai.devices.imeiHashes", names=["imeiHashes"])
CONCEPT = Candidate(kind="concept", id="license", names=["라이선스"])


def test_a_sure_same_is_taken_a_concept_is_a_kind_and_the_unsure_are_proposed():
    links = judge(
        [entity("e1", COLUMN, CONCEPT), entity("e2", COLUMN)],
        answered(
            ("e1", [{"candidate": 0, "relation": "same", "confidence": 0.93, "why": "같은 필드"}]),
            (
                "e2",
                [
                    {"candidate": 0, "relation": "same", "confidence": 0.6},
                    # A candidate not asked about, and an entity not asked about: dropped.
                    {"candidate": 7, "relation": "same", "confidence": 0.99},
                ],
            ),
            ("e9", [{"candidate": 0, "relation": "same", "confidence": 0.99}]),
        ),
        "m",
    )
    assert [(link.entity, link.relation, link.status) for link in links] == [
        ("e1", "same", "accepted"),
        ("e2", "same", "proposed"),
    ]
    [kind] = judge(
        [entity("e1", CONCEPT)],
        answered(("e1", [{"candidate": 0, "relation": "same", "confidence": 0.9}])),
        "m",
    )
    assert (kind.relation, kind.status) == ("kind_of", "accepted")


def test_two_sure_sames_of_one_entity_are_left_to_a_person():
    other = Candidate(kind="term", id="imeiHashes", names=["imeiHashes"])
    links = judge(
        [entity("e1", COLUMN, other)],
        answered(
            (
                "e1",
                [
                    {"candidate": 0, "relation": "same", "confidence": 0.9},
                    {"candidate": 1, "relation": "same", "confidence": 0.9},
                ],
            )
        ),
        "m",
    )
    assert {link.status for link in links} == {"proposed"}


def analysis(*names):
    return DocumentAnalysis(
        project_id="p",
        document_id="schema",
        version=1,
        created_at=datetime.now(UTC),
        model="m",
        prompt_version="v",
        entities=[
            DocumentEntity(id=f"e{n}", name=name, concept="data_field", mentions=[MENTION])
            for n, name in enumerate(names)
        ],
    )


def test_a_name_judged_once_a_run_and_an_unanswered_batch_left_unjudged():
    asked = []

    def converse(**request):
        asked.append(request)
        return answered(("e0", [{"candidate": 0, "relation": "same", "confidence": 0.95}]))()

    described = {("column", COLUMN.id): (["imeiHashes"], "단말 IMEI 해시")}
    found = link_analysis(
        analysis("imeiHashes", "imeiHashes", "unknown"),
        "schema.xlsx",
        SNAPSHOT,
        lambda _s, text, _k: [("column", COLUMN.id)] if "imei" in text else [],
        described,
        converse,
        "m",
    )
    # Two entities of one name: one judged, its links the other's too; none found, none asked.
    assert len(asked) == 1
    assert [(link.entity, link.status) for link in found.links] == [
        ("e0", "accepted"),
        ("e1", "accepted"),
    ]
    failed = link_analysis(
        analysis("imeiHashes"),
        "schema.xlsx",
        SNAPSHOT,
        lambda *_: [("column", COLUMN.id)],
        described,
        lambda **_: (_ for _ in ()).throw(TimeoutError("model")),
        "m",
    )
    assert failed.links == [] and failed.unjudged == ["e0"]


def test_the_links_are_in_the_documents_graph_under_the_knowledges_own_iris():
    links = DocumentLinks(
        project_id="p",
        document_id="schema",
        analysis_version=1,
        knowledge_version=3,
        model="m",
        created_at=datetime.now(UTC),
        links=[
            {
                "entity": "e0",
                "kind": "column",
                "item": COLUMN.id,
                "relation": "same",
                "confidence": 0.95,
                "status": "accepted",
            },
            {
                "entity": "e0",
                "kind": "concept",
                "item": "license",
                "relation": "related",
                "confidence": 0.5,
                "status": "proposed",
            },
        ],
    )
    document = Document(
        id="schema",
        project_id="p",
        name="schema.xlsx",
        media_type="text/plain",
        uploaded_by="u",
        uploaded_at=datetime.now(UTC),
    )
    g = document_graph(document, analysis("imeiHashes"), set(), links=links, snapshot=SNAPSHOT)
    entity_iri = URIRef("urn:knoria:p:document/schema/entity/e0")
    column = column_property(SNAPSHOT, "jai.devices", "imeiHashes")
    assert set(g.objects(entity_iri, SKOS.exactMatch)) == {column}
    # A proposal is said with how sure, never as a match.
    assert concept_class(SNAPSHOT, "license") not in set(g.objects(entity_iri, SKOS.relatedMatch))
    assert len(list(g.objects(entity_iri, URIRef("urn:knoria:vocab#link")))) == 2
