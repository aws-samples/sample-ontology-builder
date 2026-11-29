import re
from types import SimpleNamespace

import pytest

from adapters.execution import document_pipeline, lambdas
from knoria_worker import graph_loader


class Listed:
    """The named-graph listing (named_graphs.DynamoNamedGraphs), in memory."""

    def __init__(self, names=()):
        self.listed = list(names)

    def add(self, project_id, names):
        self.listed += [n for n in names if n not in self.listed]

    def names(self, project_id, under=""):
        return [n for n in self.listed if n.startswith(under)]


@pytest.fixture(autouse=True)
def listed(monkeypatch):
    found = Listed()
    monkeypatch.setattr(graph_loader, "DynamoNamedGraphs", lambda _: found)
    return found


def test_one_document_version_is_loaded_in_one_mutation_request(monkeypatch):
    calls = []
    monkeypatch.setattr(graph_loader.graph, "update", lambda endpoint, query: calls.append(query))
    count = graph_loader.load_document("endpoint", "urn:document:v2", '<urn:s> <urn:p> "value" .')
    assert count == 1 and len(calls) == 1
    assert calls[0].startswith("CLEAR SILENT GRAPH <urn:document:v2>; INSERT DATA")
    assert '"value"' in calls[0]


def test_loading_a_new_document_version_does_not_drop_earlier_graphs(monkeypatch, listed):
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
        graph_loader, "drop", lambda *_: pytest.fail("Historical graphs must remain")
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
    # Listed before it is written: a graph is never in Neptune with no name beside it.
    assert listed.listed == ["urn:knoria:p:graph/document/d/v0002"]


class Neptune:
    """The graph: which names it holds; a SELECT answers those its VALUES name."""

    def __init__(self, held):
        self.held, self.asked, self.sent = set(held), [], []

    def select(self, endpoint, query, timeout=20):
        self.asked.append(query)
        named = re.findall(r"<([^>]+)>", query.split("VALUES", 1)[1]) if "VALUES" in query else []
        return [{"g": {"value": n}} for n in named if n in self.held]

    def update(self, endpoint, update):
        self.sent.append(update)
        self.held -= set(re.findall(r"DROP SILENT GRAPH <([^>]+)>", update))


def test_a_deleted_documents_graphs_are_dropped_by_name_not_found_by_listing(monkeypatch, listed):
    """Its versions up to the one it had, and any listed under it; another document's
    whose id begins alike stays, and Neptune is never read whole."""
    g = "urn:knoria:p:graph/document/"
    neptune = Neptune([g + "d", g + "d/v0001", g + "d/v0003", g + "d10/v0001"])
    listed.listed = [g + "d/v0003", g + "d10/v0001"]
    monkeypatch.setenv("KNORIA_GRAPH_ENDPOINT", "endpoint")
    monkeypatch.setattr(
        graph_loader,
        "get_settings",
        lambda: SimpleNamespace(table_name="t", artifact_bucket="a", document_bucket="d"),
    )
    monkeypatch.setattr(graph_loader, "DynamoKnowledgeRepository", lambda _: object())
    monkeypatch.setattr(graph_loader, "S3ArtifactStore", lambda _: object())
    monkeypatch.setattr(graph_loader.graph, "select", neptune.select)
    monkeypatch.setattr(graph_loader.graph, "update", neptune.update)
    result = graph_loader.handler(
        {"project_id": "p", "document_id": "d", "key": None, "version": 2}, None
    )
    assert result == {"dropped": 3, "remaining": 0}
    assert neptune.held == {g + "d10/v0001"}
    assert not any("STRSTARTS" in q for q in neptune.asked)


def test_a_drop_past_its_deadline_says_what_is_left_for_the_next_call(monkeypatch):
    neptune = Neptune(["urn:a", "urn:b", "urn:c"])
    monkeypatch.setattr(graph_loader.graph, "select", neptune.select)
    monkeypatch.setattr(graph_loader.graph, "update", neptune.update)
    clock = iter([0.0, 5.0])
    monkeypatch.setattr(graph_loader.time, "monotonic", lambda: next(clock))
    assert graph_loader.drop("endpoint", ["urn:a", "urn:b", "urn:c", "urn:gone"], 1.0) == (1, 2)
    # Called again, it goes on from what is left; a name already gone costs nothing.
    monkeypatch.setattr(graph_loader.time, "monotonic", lambda: 0.0)
    assert graph_loader.drop("endpoint", ["urn:a", "urn:b", "urn:c"], float("inf")) == (2, 0)
    assert neptune.held == set()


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
    monkeypatch.setattr(graph_loader, "drop", lambda *_: pytest.fail("Collected live v3"))
    assert graph_loader.handler({"project_id": "p", "version": 2}, None)["loaded"]
    assert len(loaded) == 2 and all(name.endswith("/v0002") for name in loaded)
    assert saved[0]["update"]["graph_loaded"]


def test_a_slow_version_load_is_tried_again_then_recorded_never_raised(monkeypatch):
    monkeypatch.setenv("KNORIA_GRAPH_ENDPOINT", "endpoint")
    version = SimpleNamespace(
        version=2,
        status="published",
        ontology_key="ontology",
        mapping_key="mapping",
        graph_manifest_key="",
        model_copy=lambda **kwargs: kwargs,
    )
    saved = []
    monkeypatch.setattr(
        graph_loader,
        "get_settings",
        lambda: SimpleNamespace(table_name="table", artifact_bucket="artifacts"),
    )
    monkeypatch.setattr(
        graph_loader,
        "DynamoKnowledgeRepository",
        lambda _: SimpleNamespace(get=lambda *_: version, put_version=saved.append),
    )
    monkeypatch.setattr(
        graph_loader, "S3ArtifactStore", lambda _: SimpleNamespace(get_json=lambda key: "")
    )
    monkeypatch.setattr(graph_loader.time, "sleep", lambda _s: None)
    tries = []

    def slow_once(_endpoint, name, _turtle):
        tries.append(name)
        if len(tries) == 1:
            raise TimeoutError("The read operation timed out")
        return 1

    monkeypatch.setattr(graph_loader, "load", slow_once)
    # The analysis's publish waits on this call: a slow read is tried again, not raised.
    assert graph_loader.handler({"project_id": "p", "version": 2}, None)["loaded"]
    assert saved[-1]["update"]["graph_loaded"]

    def slow(*_):
        raise TimeoutError("The read operation timed out")

    monkeypatch.setattr(graph_loader, "load", slow)
    saved.clear()
    result = graph_loader.handler({"project_id": "p", "version": 2}, None)
    assert result["loaded"] is False
    assert saved == [{"update": {"graph_error": "The read operation timed out"}}]


def test_loaded_modules_are_found_sixteen_names_a_read(monkeypatch):
    from application.knowledge.graph_artifacts import GraphManifest, GraphModule

    modules = [
        GraphModule(
            digest=f"{n:064x}",
            key=f"projects/p/knowledge/graph-modules/{n:064x}.nt",
            triples=1,
        )
        for n in range(40)
    ]
    manifest = GraphManifest(project_id="p", version=1, graphs={"ontology": modules, "mapping": []})
    reads, updates = [], []

    def select(endpoint, text, timeout=20, **_):
        reads.append((text.count("<urn:"), timeout))
        return [
            {"g": {"value": name}}
            for name in graph_loader.manifest_names(manifest)[0].values()
            if f"<{name}>" in text
        ]

    monkeypatch.setattr(graph_loader.graph, "select", select)
    monkeypatch.setattr(graph_loader.graph, "update", lambda _, text: updates.append(text))
    graph_loader.load_modules("endpoint", manifest, SimpleNamespace())
    assert [n for n, _ in reads] == [16, 16, 8]
    assert all(t >= 120 for _, t in reads)
    assert len(updates) == 1  # every module was there: the version graph assembled only
