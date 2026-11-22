import json
import time

from core.project_graph.index import SEARCH_INDEX
from packages.apps.api.tests.test_project_graph import seed


def test_thousand_publications_use_overviews_and_batched_search_without_reviews(
    app,
    client,
    as_user,
    monkeypatch,
):
    project = client.post("/projects", json={"name": "Scale"}, headers=as_user("alice")).json()[
        "id"
    ]
    for index in range(1000):
        seed(app, project, id=f"page-{index:04d}", text=f"Topic {index:04d} has its own source.")
    service = app.state.project_graph
    offset, batch = 0, ""
    start = time.perf_counter()
    while True:
        written = service.refresh(project, limit=16, offset=offset, batch=batch)
        assert written["model_calls"] == written["analysis_jobs"] == 0
        if written["next"] is None:
            break
        offset, batch = written["next"], written["batch"]
    built_seconds = time.perf_counter() - start
    reads = []
    original = app.state.artifacts.get_json

    def measured(key):
        reads.append(key)
        return original(key)

    monkeypatch.setattr(app.state.artifacts, "get_json", measured)
    service._cache.clear()
    start = time.perf_counter()
    overview = service.read(project, "alice")
    overview_seconds = time.perf_counter() - start
    assert len(overview["nodes"]) == 60
    assert not any("/fragments/" in key for key in reads), (
        "The first view must not open 1,000 detailed source files"
    )
    assert len(json.dumps(overview).encode()) < 500_000
    ids = [node["id"] for node in overview["nodes"]]
    assert [node["id"] for node in service.read(project, "alice")["nodes"]] == ids
    found = service.read(project, "alice", manifest=overview["basis"]["manifest"], query="0999")
    assert found["total"] == 1
    # The indexes tell which batch holds what the query finds: that one is read alone.
    assert len([key for key in reads if "/search/" in key]) == 1
    assert len([key for key in reads if f"/{SEARCH_INDEX}/" in key]) <= 63
    reads.clear()
    # A query of several words finds what any of them names, read from those batches.
    either = service.read(
        project, "alice", manifest=overview["basis"]["manifest"], query="0001 0999 absent"
    )
    assert either["total"] == 2
    # 0001's batch is read; 0999's is kept from the read before.
    assert len([key for key in reads if "/search/" in key]) == 1
    assert not [key for key in reads if f"/{SEARCH_INDEX}/" in key]
    # Published before indexes were written: a query indexes each batch once, and finds
    # the same.
    store = app.state.artifacts
    indexes = [key for key in list(store._items) if f"/{SEARCH_INDEX}/" in key]
    assert indexes and service.artifacts is store
    for key in indexes:
        store.delete(key)
    service._search_indexes.clear()
    assert service.read(project, "alice", query="0999")["total"] == 1
    assert sorted(key for key in store._items if f"/{SEARCH_INDEX}/" in key) == sorted(indexes)
    assert not any("/fragments/" in key for key in reads)
    assert app.state.knowledge.active(project) is None
    assert not app.state.knowledge_changes.pending(project)
    assert not app.state.expansion_records.page(project, "CASE#")[0]
    again = service.refresh(project, limit=16)
    assert again["reused"] == 16 and again["completed"] == 0
    print(
        {
            "synthetic_pages": 1000,
            "build_seconds": round(built_seconds, 3),
            "overview_seconds": round(overview_seconds, 3),
            "overview_bytes": len(json.dumps(overview).encode()),
            "search_artifact_reads": len(reads),
        }
    )
