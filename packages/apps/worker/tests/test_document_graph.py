from types import SimpleNamespace

import pytest

from adapters.execution import document_pipeline, lambdas
from knoria_worker import graph_loader


def test_one_document_version_is_loaded_in_one_mutation_request(monkeypatch):
    calls = []
    monkeypatch.setattr(graph_loader.graph, "update", lambda endpoint, query: calls.append(query))
    count = graph_loader.load_document("endpoint", "urn:document:v2", '<urn:s> <urn:p> "value" .')
    assert count == 1 and len(calls) == 1
    assert calls[0].startswith("CLEAR SILENT GRAPH <urn:document:v2>; INSERT DATA")
    assert '"value"' in calls[0]


def test_loading_a_new_document_version_does_not_drop_earlier_graphs(monkeypatch):
    monkeypatch.setenv("KNORIA_GRAPH_ENDPOINT", "endpoint")
    monkeypatch.setattr(
        graph_loader,
        "get_settings",
        lambda: SimpleNamespace(
            table_name="table",
            artifact_bucket="artifacts",
            document_bucket="documents",
        ),
    )
    monkeypatch.setattr(graph_loader, "DynamoKnowledgeRepository", lambda _: object())
    monkeypatch.setattr(
        graph_loader,
        "S3ArtifactStore",
        lambda _: SimpleNamespace(
            get_json=lambda key: '<urn:s> <urn:p> "value" .',
        ),
    )
    monkeypatch.setattr(graph_loader, "load_document", lambda *_: 1)
    monkeypatch.setattr(
        graph_loader, "drop_others", lambda *_: pytest.fail("Historical graphs must remain")
    )
    result = graph_loader.handler(
        {
            "project_id": "p",
            "document_id": "d",
            "version": 2,
            "key": "new-version.ttl",
        },
        None,
    )
    assert result["loaded"] is True


def test_document_publication_waits_for_graph_confirmation(monkeypatch):
    calls = []
    monkeypatch.setattr(
        lambdas, "call", lambda name, body, **kw: calls.append((name, body, kw)) or {"loaded": True}
    )
    monkeypatch.setattr(
        lambdas, "start", lambda *_: pytest.fail("Publication must wait for its result")
    )
    loader = document_pipeline.lambda_graph_loader("graph")
    loader("p", "d", "new-version.ttl", 2)
    assert calls[0][1]["version"] == 2 and calls[0][2]["read_timeout"] == 300


def test_delayed_knowledge_load_never_collects_other_versions(monkeypatch):
    monkeypatch.setenv("KNORIA_GRAPH_ENDPOINT", "endpoint")
    version = SimpleNamespace(
        version=2,
        status="published",
        ontology_key="ontology",
        mapping_key="mapping",
        graph_manifest_key="",
        model_copy=lambda **kwargs: kwargs,
    )
    saved, loaded = [], []
    monkeypatch.setattr(
        graph_loader,
        "get_settings",
        lambda: SimpleNamespace(
            table_name="table",
            artifact_bucket="artifacts",
        ),
    )
    monkeypatch.setattr(
        graph_loader,
        "DynamoKnowledgeRepository",
        lambda _: SimpleNamespace(
            get=lambda *_: version,
            put_version=saved.append,
        ),
    )
    monkeypatch.setattr(
        graph_loader,
        "S3ArtifactStore",
        lambda _: SimpleNamespace(
            get_json=lambda key: '<urn:s> <urn:p> "value" .',
        ),
    )
    monkeypatch.setattr(graph_loader, "load", lambda _, name, __: loaded.append(name) or 1)
    monkeypatch.setattr(graph_loader, "drop_others", lambda *_: pytest.fail("Collected live v3"))
    assert graph_loader.handler({"project_id": "p", "version": 2}, None)["loaded"]
    assert len(loaded) == 2 and all(name.endswith("/v0002") for name in loaded)
    assert saved[0]["update"]["graph_loaded"]
