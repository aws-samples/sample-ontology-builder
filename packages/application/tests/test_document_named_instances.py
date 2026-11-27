"""A document that calls an instance by a name of its own (강남점, the store numbered 1)
ties the name to the concept's own key, and the name becomes a definition of the document:
the value labelled, read by a question saying the name, as the document's (not approved)
(core/documents/resolve.py own_keys, application/knowledge/document_definitions.py
named_instances). Synthetic: a store table, and a customer table whose store number has
no verified join to it (another identity scope)."""

from datetime import UTC, datetime

from application.artifacts import InMemoryArtifactStore
from application.knowledge.document_definitions import named_instances, pending
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from core.documents.model import (
    Attribute,
    Document,
    DocumentAnalysis,
    DocumentEntity,
    Evidence,
)
from core.documents.resolve import instance_names, link, own_keys
from core.knowledge.concepts import derive_concepts, entity_iri
from core.knowledge.document_definitions import with_document_labels
from core.knowledge.model import ColumnKnowledge, Concept, KnowledgeSnapshot, TableKnowledge

NOW = datetime(2026, 11, 27, tzinfo=UTC)
IDS = {"store": "table_" + "a" * 32, "customer": "table_" + "b" * 32}


def snapshot() -> KnowledgeSnapshot:
    def table(name, columns, key):
        return TableKnowledge(
            id=IDS[name],
            database="shop",
            name=name,
            source_id="s",
            columns=[ColumnKnowledge(name=c, type="string", values=v) for c, v in columns],
            key_columns=key,
            key_verified=True,
        )

    return derive_concepts(
        KnowledgeSnapshot(
            project_id="p",
            version=1,
            created_at=NOW,
            analysis_runs=[],
            schema_version=3,
            identifier_format="scoped-v1",
            identifier_manifest="first-version:scoped-v1",
            tables=[
                table("store", [("store_id", ["1", "2"]), ("city", ["Seoul"])], ["store_id"]),
                table(
                    "customer", [("customer_id", ["7"]), ("store_id", ["1", "2"])], ["customer_id"]
                ),
            ],
            joins=[],
            code_domains=[],
            metrics=[],
            concepts=[
                Concept(
                    name="store",
                    label="매장",
                    identifiers=[f"{IDS['store']}.store_id", f"{IDS['customer']}.store_id"],
                )
            ],
        )
    )


def quoted(text: str, segment: int = 0) -> Evidence:
    return Evidence(segment=segment, quote=text, start=0, end=len(text))


def store(name: str, number: str, aliases=()) -> DocumentEntity:
    return DocumentEntity(
        id=f"e-{number}",
        name=name,
        aliases=list(aliases),
        concept="store",
        attributes=[Attribute(name="매장 번호", value=number, evidence=quoted(number))],
        mentions=[quoted(f"{number} {name}")],
    )


DOCUMENT = Document(
    id="doc",
    project_id="p",
    name="지표 정의서.docx",
    media_type="application/pdf",
    uploaded_by="alice",
    uploaded_at=NOW,
    status="analyzed",
    analysis_version=1,
    sha256="d" * 64,
)


def analysis(*entities: DocumentEntity) -> DocumentAnalysis:
    return DocumentAnalysis(
        project_id="p",
        document_id="doc",
        version=1,
        created_at=NOW,
        model="synthetic",
        prompt_version="1",
        knowledge_version=1,
        entities=list(entities),
    )


def test_a_value_in_an_unjoined_column_does_not_make_the_concepts_own_key_ambiguous():
    s = snapshot()
    own, other = s.concepts[0].bindings
    assert own.identity and not other.identity and own.identity_scope != other.identity_scope
    names = instance_names(s)
    entity = store("강남점", "1", ["1호점"])
    # Without the concept's own key preferred: two candidates, none chosen (as before).
    assert link(entity, "p", names).by == "document"
    tied = link(entity, "p", names, "doc", own_keys(s))
    assert tied.by == "key"
    assert tied.iri == entity_iri("p", "store", ["1"], scope=own.identity_scope)


def test_two_identity_keys_of_one_concept_stay_unchosen():
    s = snapshot()
    both = s.model_copy(
        update={
            "concepts": [
                s.concepts[0].model_copy(
                    update={
                        "bindings": [
                            b.model_copy(update={"identity": True}) for b in s.concepts[0].bindings
                        ]
                    }
                )
            ]
        }
    )
    tied = link(store("강남점", "1"), "p", instance_names(both), "doc", own_keys(both))
    assert tied.by == "document" and len(tied.candidates) == 2


def test_a_documents_name_for_a_store_labels_its_number_and_reads_as_the_documents():
    s = snapshot()
    found = named_instances(s, DOCUMENT, analysis(store("강남점", "1", ["1", "1호점", "본점"])))
    assert [d.word for d in found] == ["강남점"]
    [d] = found
    assert d.usable and d.concepts == ["store"]
    assert d.structure["code_labels"] == [
        {"table": IDS["store"], "column": "store_id", "value": "1", "label": "강남점"}
    ]
    # The key value itself is no other name of it.
    assert "1호점" in d.meaning and "본점" in d.meaning and "(1," not in d.meaning
    # A question reads the store's number with the document's name beside it.
    held = s.model_copy()
    held._document_definitions = found
    labelled = with_document_labels(held, "지난달 강남점 매출은?")
    column = next(
        c
        for t in labelled.tables
        if t.id == IDS["store"]
        for c in t.columns
        if c.name == "store_id"
    )
    assert column.value_labels["1"].meaning == "강남점"


def test_an_instance_the_data_names_so_or_by_no_key_is_no_definition():
    s = snapshot()
    by_data = DocumentEntity(
        id="e-x", name="1", concept="store", mentions=[quoted("1")]
    )  # named by its key value
    nowhere = store("판교점", "9")  # no store 9
    other = DocumentEntity(
        id="e-y",
        name="Seoul",
        concept="city",
        mentions=[quoted("Seoul")],
    )
    assert named_instances(s, DOCUMENT, analysis(by_data, nowhere, other)) == []


def test_registration_keeps_the_named_instance_for_questions():
    artifacts = InMemoryArtifactStore()
    knowledge = InMemoryKnowledgeRepository()
    publish_version(
        artifacts, knowledge, snapshot(), origin="test", applied="automatic", replaces=None
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    intake = ExpansionIntake(
        registry, identifiers=InMemoryIdentifierRepository(), knowledge=knowledge
    )
    intake.document(DOCUMENT, analysis(store("강남점", "1"), store("판교점", "2")))
    held = pending(registry.records, "p")
    assert sorted(d.word for d in held) == ["강남점", "판교점"]
    assert all(d.usable and d.structure["code_labels"] for d in held)
    # Registered again unchanged: the same two, no more.
    intake.document(DOCUMENT, analysis(store("강남점", "1"), store("판교점", "2")))
    assert len(pending(registry.records, "p")) == 2
