"""Membership may remove only reads whose complete versioned graph cannot match."""

from datetime import UTC, datetime

import pytest
from rdflib import Dataset, URIRef

from core.documents.evidence import (
    CHUNK,
    Asked,
    document_graph_name,
    evidence_requests,
    graph_evidence_rows,
    read_evidence,
)
from core.documents.evidence_index import graph_membership, membership_key
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentEntity,
    DocumentStatement,
    EntityLink,
    Evidence,
)
from core.documents.rdf import document_graph

NOW = datetime(2026, 11, 5, tzinfo=UTC)


def document(number: int) -> Document:
    return Document(
        id=f"d{number:03}",
        project_id="p",
        name=f"Document {number}",
        media_type="text/plain",
        uploaded_by="author",
        uploaded_at=NOW,
        analysis_version=1,
        concepts={"game": 1},
    )


def published(number: int, term: str = "other", count: int = 1):
    doc = document(number)
    statements = [
        DocumentStatement(
            id=f"s{at}",
            kind="definition",
            term=term,
            text=f"{doc.id} definition {at}",
            evidence=Evidence(segment=at, start=0, end=1, quote=f"{doc.id} quote {at}"),
        )
        for at in range(count)
    ]
    analysis = DocumentAnalysis(
        project_id="p",
        document_id=doc.id,
        version=1,
        created_at=NOW,
        model="synthetic",
        prompt_version="test",
        statements=statements,
    )
    graph = document_graph(doc, analysis, set())
    index = graph_membership(graph, "p", doc.id, 1)
    assert index is not None
    return doc.model_copy(update={"evidence_index": index}), graph


def test_empty_whole_chunks_are_skipped_without_compacting_nonempty_queries():
    documents = [published(i, "NPU" if i == CHUNK + 3 else "other")[0] for i in range(120)]
    [request] = evidence_requests("p", documents, Asked([], ["NPU"], []))
    # The matching graph stays in its original group and position, surrounded by
    # all 49 nonmatching graphs, with precisely the same per-query LIMIT.
    assert request.graphs == [
        document_graph_name("p", f"d{i:03}", 1) for i in range(CHUNK, CHUNK * 2)
    ]
    assert request.words == ["NPU"] and request.entities == []
    assert evidence_requests("p", documents, Asked([], ["npu"], [])) == []
    assert evidence_requests("p", documents, Asked([], [" NPU"], [])) == []


@pytest.mark.parametrize(
    "change",
    [
        lambda raw: None,
        lambda raw: {**raw, "format": "future-version"},
        lambda raw: {**raw, "complete": False},
        lambda raw: {**raw, "complete": 1},
        lambda raw: {key: value for key, value in raw.items() if key != "complete"},
        lambda raw: {key: value for key, value in raw.items() if key != "format"},
        lambda raw: {**raw, "analysis_version": 2},
        lambda raw: {**raw, "project_id": "other"},
        lambda raw: {**raw, "document_id": "other"},
        lambda raw: {**raw, "keys": []},
        lambda raw: {**raw, "digest": "0" * 64},
        lambda raw: "malformed",
    ],
)
def test_unknown_or_broken_receipts_keep_the_original_graph_read(change):
    indexed, _ = published(0)
    raw = indexed.model_dump()
    raw["evidence_index"] = change(raw["evidence_index"])
    restored = Document.model_validate(raw)
    requests = evidence_requests("p", [restored], Asked([], ["NPU"], []))
    assert len(requests) == 1
    assert requests[0].graphs == [document_graph_name("p", indexed.id, 1)]


def test_a_valid_receipt_of_an_old_analysis_cannot_rule_out_the_current_graph():
    indexed, _ = published(0)
    newer = indexed.model_copy(update={"analysis_version": 2})
    [request] = evidence_requests("p", [newer], Asked([], ["NPU"], []))
    assert request.graphs == [document_graph_name("p", indexed.id, 2)]


def test_one_legacy_document_keeps_its_entire_original_chunk():
    documents = [published(i)[0] for i in range(110)]
    documents[73] = documents[73].model_copy(update={"evidence_index": None})
    [request] = evidence_requests("p", documents, Asked([], ["NPU"], []))
    assert request.graphs == [
        document_graph_name("p", f"d{i:03}", 1) for i in range(CHUNK, CHUNK * 2)
    ]


def test_indexed_queries_return_identical_evidence_even_when_each_query_hits_its_limit():
    dataset = Dataset()
    documents = []
    for number in range(120):
        doc, graph = published(
            number,
            "NPU" if number in {52, 109} else "other",
            count=40 if number == 52 else 1,
        )
        documents.append(doc)
        for triple in graph:
            dataset.graph(URIRef(document_graph_name("p", doc.id, 1))).add(triple)
    asked = Asked([], ["NPU"], [])
    legacy = [doc.model_copy(update={"evidence_index": None}) for doc in documents]
    before = evidence_requests("p", legacy, asked)
    after = evidence_requests("p", documents, asked)
    assert after == before[1:]

    def read(requests):
        def select(query):
            return [
                {key: {"value": str(value)} for key, value in row.asdict().items()}
                for row in dataset.query(query)
            ]

        rows = [row for request in requests for row in graph_evidence_rows(select, *request)]
        return rows, read_evidence(rows, asked.words)

    # Raw result order and multiplicity agree, not only the final top eight.
    assert read(before) == read(after)


def test_entity_membership_uses_actual_rdf_resolution_not_claimed_link_iris():
    doc = document(0)
    shared = "urn:knoria:p:entity/game/G"
    evidence = Evidence(segment=0, start=0, end=4, quote="game")
    analysis = DocumentAnalysis(
        project_id="p",
        document_id=doc.id,
        version=1,
        created_at=NOW,
        model="synthetic",
        prompt_version="test",
        entities=[
            DocumentEntity(
                id="e",
                name="Game",
                concept="game",
                mentions=[evidence],
                link=EntityLink(iri=shared, by="key", model_read=True),
            )
        ],
        statements=[
            DocumentStatement(
                id="s", kind="fact", text="Game fact", entities=["e"], evidence=evidence
            )
        ],
    )
    graph = document_graph(doc, analysis, set())
    index = graph_membership(graph, "p", doc.id, 1)
    assert index is not None
    indexed = doc.model_copy(update={"evidence_index": index})
    assert evidence_requests("p", [indexed], Asked([shared], [], ["game"])) == []
    # Explicit, non-model-read resolution really writes the shared entity IRI.
    analysis.entities[0].link.model_read = False
    graph = document_graph(doc, analysis, set())
    index = graph_membership(graph, "p", doc.id, 1)
    indexed = doc.model_copy(update={"evidence_index": index})
    [request] = evidence_requests("p", [indexed], Asked([shared], [], ["game"]))
    assert request.entities == [shared]


def test_large_graphs_and_graphs_of_another_version_remain_unknown():
    doc, graph = published(0)
    assert graph_membership(graph, "p", doc.id, 2) is None
    assert graph_membership(graph, "p", "other", 1) is None
    from rdflib import Literal

    from core.knowledge.rdf import KN

    for at in range(1000):
        graph.add((URIRef(f"urn:knoria:p:extra/{at}"), KN["term"], Literal(f"term-{at}")))
    assert graph_membership(graph, "p", doc.id, 1) is None


def test_receipts_store_no_source_terms_and_survive_json_roundtrip():
    doc, _ = published(0, "민감한 제품 지표")
    raw = doc.model_dump_json()
    assert "민감한 제품 지표" not in raw
    restored = Document.model_validate_json(raw)
    assert restored == doc
    assert membership_key("term", "민감한 제품 지표") in restored.evidence_index.keys
