"""The ontology's business layer: a concept's broader concepts (rdfs:subClassOf), kept
acyclic, shown to the writer with the narrower ones, and proposed by a model over the
analysis's record kinds, checked before a person applies it."""

from datetime import UTC, datetime

import pytest
from rdflib import RDFS

from core.knowledge.edit import ConceptAdd, ConceptUpdate, EditError, apply_changes
from core.knowledge.hierarchy import TOOL, propose
from core.knowledge.model import Concept, KnowledgeSnapshot
from core.knowledge.rdf import concept_class, ontology_graph
from core.query.intent import ancestors, concepts_shown


def snapshot(*concepts):
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[],
        joins=[],
        code_domains=[],
        metrics=[],
        concepts=list(concepts),
    )


KME = Concept(name="kme_license", label="KME 라이선스")
KC = Concept(name="kc_license", label="KC 라이선스")


def test_a_concept_put_under_a_broader_one_is_its_subclass_and_never_its_own_kind():
    known = apply_changes(
        snapshot(KME, KC),
        [
            ConceptAdd(name="license", label="라이선스", synonyms=["license"]),
            ConceptUpdate(concept="kme_license", broader=["license"]),
            ConceptUpdate(concept="kc_license", broader=["license"]),
        ],
    )
    graph = ontology_graph(known)
    assert (
        concept_class(known, "kme_license"),
        RDFS.subClassOf,
        concept_class(known, "license"),
    ) in graph
    assert ancestors(known, "kc_license") == ["license"]
    with pytest.raises(EditError):
        apply_changes(known, [ConceptUpdate(concept="license", broader=["kme_license"])])
    with pytest.raises(EditError):
        apply_changes(known, [ConceptUpdate(concept="kc_license", broader=["nothing"])])
    # The writer sees the narrower one a column is of, and the broader one it is a kind of.
    shown = concepts_shown(known, {("t", "id"): {"is": "kme_license"}})
    assert [(c["name"], c.get("kind_of")) for c in shown] == [
        ("kme_license", ["license"]),
        ("license", None),
    ]


def test_the_proposal_keeps_given_names_and_adds_a_broader_concept_once():
    def converse(**_request):
        said = {
            "broader": [
                {
                    "name": "license",
                    "label": "라이선스",
                    "narrower": ["kme_license", "kc_license", "made_up"],
                    "document_kinds": ["라이선스"],
                    "why": "모두 라이선스 기록",
                },
                {"name": "empty", "label": "빈 것", "narrower": ["made_up"]},
            ]
        }
        return {"output": {"message": {"content": [{"toolUse": {"name": TOOL, "input": said}}]}}}

    changes, evidence = propose(
        snapshot(KME, KC), [("라이선스", "Knox Suite"), ("라이선스", "KPE")], converse, "m"
    )
    assert [c.kind for c in changes] == ["concept.add", "concept.update", "concept.update"]
    assert changes[0].name == "license"
    assert {c.concept: c.broader for c in changes[1:]} == {
        "kc_license": ["license"],
        "kme_license": ["license"],
    }
    assert evidence[0] == ["모두 라이선스 기록", "document-kind:라이선스"]
    # Applied, it holds: no name the knowledge lacks, no cycle.
    apply_changes(snapshot(KME, KC), changes)


def test_a_broader_concept_the_knowledge_holds_by_another_name_takes_the_narrower_ones():
    vendor = Concept(name="vendor", label="공급사", synonyms=["벤더"])
    preferred = Concept(name="preferred_vendor", label="우선 공급사")

    def converse(**_request):
        said = {
            "broader": [{"name": "supplier", "label": "벤더", "narrower": ["preferred_vendor"]}]
        }
        return {"output": {"message": {"content": [{"toolUse": {"name": TOOL, "input": said}}]}}}

    changes, _ = propose(snapshot(vendor, preferred), [], converse, "m")
    assert [(c.kind, getattr(c, "broader", None)) for c in changes] == [
        ("concept.update", ["vendor"])
    ]
