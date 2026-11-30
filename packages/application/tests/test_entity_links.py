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
            id="kai.devices",
            source_id="kai",
            database="kai",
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


COLUMN = Candidate(kind="column", id="kai.devices.imeiHashes", names=["imeiHashes"])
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
    # Of a concept, `same` is the kind itself under another name (a synonym to propose).
    assert (kind.relation, kind.status) == ("same", "accepted")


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
    column = column_property(SNAPSHOT, "kai.devices", "imeiHashes")
    assert set(g.objects(entity_iri, SKOS.exactMatch)) == {column}
    # A proposal is said with how sure, never as a match.
    assert concept_class(SNAPSHOT, "license") not in set(g.objects(entity_iri, SKOS.relatedMatch))
    assert len(list(g.objects(entity_iri, URIRef("urn:knoria:vocab#link")))) == 2


def test_the_names_documents_call_an_item_by_are_proposed_to_it_once():
    """영수증 in one document and 청구서 in another, both taken as the concept: one change
    proposing both, with the documents saying them; a name it holds is not proposed."""
    from application.knowledge.link_synonyms import proposed_synonyms

    invoice = Concept(name="invoice", label="청구서", synonyms=["bill"])
    snapshot = SNAPSHOT.model_copy(update={"concepts": [invoice]})

    def said(document, name, relation="same", status="accepted"):
        analysis = DocumentAnalysis(
            project_id="p",
            document_id=document,
            version=1,
            created_at=datetime.now(UTC),
            model="m",
            prompt_version="v",
            entities=[DocumentEntity(id="e1", name=name, concept="doc", mentions=[MENTION])],
        )
        links = DocumentLinks(
            project_id="p",
            document_id=document,
            analysis_version=1,
            knowledge_version=3,
            model="m",
            created_at=datetime.now(UTC),
            links=[
                {
                    "entity": "e1",
                    "kind": "concept",
                    "item": "invoice",
                    "relation": relation,
                    "confidence": 0.9,
                    "status": status,
                },
            ],
        )
        return analysis, links

    changes, evidence = proposed_synonyms(
        snapshot,
        [
            said("a", "영수증"),
            said("b", "Invoice"),
            said("c", "청구서"),  # its own label
            said("d", "Receipt", status="proposed"),  # not taken
            said("e", "강남점", relation="kind_of"),  # an instance, not a name of it
        ],
    )
    [change] = changes
    # "Invoice" is its own name (normalised): only 영수증 is new, said by document a.
    assert change.kind == "concept.update" and change.synonyms == ["bill", "영수증"]
    assert evidence == {0: ["a"]}


def test_a_thing_two_documents_name_and_the_data_is_about_is_proposed_as_a_term():
    """ "Knox E-FOTA" in one document and "E-FOTA" (its other name there: "Knox E-FOTA")
    in another, both judged about the devices table: one term, its refers the table. A
    field-shaped name, one taken as an item already, or one document's alone is not."""
    from application.knowledge.link_clusters import proposed_terms

    def said(document, entities, links):
        analysis = DocumentAnalysis(
            project_id="p",
            document_id=document,
            version=1,
            created_at=datetime.now(UTC),
            model="m",
            prompt_version="v",
            entities=[
                DocumentEntity(
                    id=i,
                    name=n,
                    aliases=a,
                    concept="product",
                    proposed_concept=True,
                    mentions=[MENTION],
                )
                for i, n, a in entities
            ],
            statements=[
                {
                    "id": "s1",
                    "kind": "fact",
                    "text": "Knox E-FOTA는 펌웨어 업데이트를 관리한다.",
                    "entities": [entities[0][0]],
                    "evidence": MENTION.model_dump(),
                },
            ],
        )
        return analysis, DocumentLinks(
            project_id="p",
            document_id=document,
            analysis_version=1,
            knowledge_version=3,
            model="m",
            created_at=datetime.now(UTC),
            links=[
                {
                    "entity": e,
                    "kind": k,
                    "item": item,
                    "relation": r,
                    "confidence": c,
                    "status": "accepted" if r == "same" and c >= 0.85 else "proposed",
                }
                for e, k, item, r, c in links
            ],
        )

    read = [
        said(
            "a",
            [
                ("e1", "Knox E-FOTA", []),
                ("e2", "deviceInfo.fotaVersion", []),
                ("e3", "Knox Guard", []),
            ],
            [
                ("e1", "table", "kai.devices", "related", 0.5),
                ("e2", "table", "kai.devices", "related", 0.9),
                ("e3", "column", COLUMN.id, "same", 0.9),
            ],
        ),
        said(
            "b",
            [
                ("e1", "E-FOTA", ["Knox E-FOTA"]),
                ("e2", "deviceInfo.fotaVersion", []),
                ("e3", "Knox Guard", []),
            ],
            [("e1", "column", COLUMN.id, "related", 0.6)],
        ),
        said("c", [("e1", "Knox Manage", [])], [("e1", "table", "kai.devices", "related", 0.9)]),
    ]
    changes, evidence = proposed_terms(SNAPSHOT, read)
    [change] = changes
    assert change.term.term in {"Knox E-FOTA", "E-FOTA"}
    assert {change.term.term, *change.term.synonyms} == {"Knox E-FOTA", "E-FOTA"}
    assert [r.table for r in change.term.refers] == ["kai.devices"]
    assert change.term.meaning == "Knox E-FOTA는 펌웨어 업데이트를 관리한다."
    assert evidence == {0: ["a", "b"]}
    # A thing named about the data: never a service its tables are asked back by.
    from core.knowledge.concept_roles import scope_terms

    applied = SNAPSHOT.model_copy(update={"terms": [*SNAPSHOT.terms, change.term]})
    assert change.term.term not in {t.term for t in scope_terms(applied)}
    # A name the data holds as a column's value (a status, a product code) is the value's,
    # its label the column's: never a term of its own.
    valued = SNAPSHOT.model_copy(
        update={
            "tables": [
                t.model_copy(
                    update={
                        "columns": [
                            *t.columns,
                            ColumnKnowledge(
                                name="service", type="string", role="code", values=["E-FOTA"]
                            ),
                        ]
                    }
                )
                for t in SNAPSHOT.tables
            ]
        }
    )
    assert proposed_terms(valued, read)[0] == []


def test_an_entity_judged_one_of_a_concept_is_the_row_its_name_finds():
    """강남점 judged one 매장: looked up by its name in the store table, the one row found is
    it; 판교점, whose name finds two rows, and one not judged a kind, are none."""
    from application.documents.entity_links import instances_of
    from core.analysis.athena import QueryResult
    from core.knowledge.concepts import entity_iri
    from core.knowledge.model import ConceptBinding

    store = TableKnowledge(
        id="dvd.store",
        source_id="dvd",
        database="dvd",
        name="store",
        columns=[
            ColumnKnowledge(name="store_id", type="int", role="identifier"),
            ColumnKnowledge(name="store_name", type="string", role="dimension"),
        ],
    )
    snapshot = SNAPSHOT.model_copy(
        update={
            "tables": [store],
            "concepts": [
                Concept(
                    name="store",
                    label="매장",
                    identifiers=["dvd.store.store_id"],
                    bindings=[
                        ConceptBinding(
                            table="dvd.store", columns=["store_id"], identity=True, aligned=True
                        )
                    ],
                )
            ],
        }
    )
    entities = [
        DocumentEntity(
            id=f"e{n}",
            name=name,
            concept="branch",
            mentions=[Evidence(segment=0, start=0, end=len(name), quote=name)],
        )
        for n, name in enumerate(["강남점", "판교점", "본사"])
    ]
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="ops",
        version=1,
        created_at=datetime.now(UTC),
        model="m",
        prompt_version="v",
        entities=entities,
    )
    found = DocumentLinks(
        project_id="p",
        document_id="ops",
        analysis_version=1,
        knowledge_version=3,
        model="m",
        created_at=datetime.now(UTC),
        links=[
            {
                "entity": e,
                "kind": "concept",
                "item": "store",
                "relation": "kind_of",
                "confidence": 0.9,
                "status": "accepted",
            }
            for e in ("e0", "e1")
        ],
    )
    asked = []

    def run(lookup):
        asked.append(lookup.sql)
        return QueryResult(
            columns=lookup.columns,
            rows=[["1", "강남점"], ["2", "판교점"], ["3", "판교점"]],
            scanned_bytes=0,
        )

    tied = instances_of(analysis, found, snapshot, run)
    assert tied == {"e0": (entity_iri("p", "store", ["1"]), "store.store_name = 강남점")}
    assert len(asked) == 1 and "본사" not in asked[0]
