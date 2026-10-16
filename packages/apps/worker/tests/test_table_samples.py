from datetime import UTC, datetime
from types import SimpleNamespace

from application.artifacts import InMemoryArtifactStore
from application.projects.table_samples import SAMPLE_SCAN_BYTES, SAMPLE_TIMEOUT_S
from core.analysis.athena import QueryResult
from core.sources.catalog import Catalog, Column, Table
from knoria_worker import analysis_worker


def test_worker_checks_catalog_and_uses_sample_limits_without_active_knowledge(monkeypatch):
    artifacts = InMemoryArtifactStore()
    catalog = Catalog(
        captured_at=datetime.now(UTC),
        databases=["db"],
        tables=[
            Table(database="db", name="t", columns=[Column(name="id", type="string")]),
        ],
    )
    artifacts.put_json("catalog", catalog.model_dump_json())
    source = SimpleNamespace(capture=SimpleNamespace(catalog_key="catalog"))
    runner = SimpleNamespace(artifacts=artifacts, sources=SimpleNamespace(get=lambda *_: source))
    monkeypatch.setattr(analysis_worker, "_questions", lambda: runner)
    calls = []

    def query_factory(source, consume, cap, *, timeout_s):
        def run(sql):
            calls.append((sql, cap, timeout_s))
            return QueryResult(["id"], [["one"]], 123)

        return run

    monkeypatch.setattr(analysis_worker, "source_query", query_factory)
    event = {
        "project_id": "p",
        "source_id": "s",
        "database": "db",
        "table": "t",
        "sql": "SELECT * FROM db.t",
    }
    result = analysis_worker._source_sample(event)
    assert result["rows"] == [["one"]]
    assert calls == [("SELECT * FROM db.t\nLIMIT 101", SAMPLE_SCAN_BYTES, SAMPLE_TIMEOUT_S)]
    refused = analysis_worker._source_sample(event | {"sql": "SELECT * FROM db.other"})
    assert "failed" in refused and len(calls) == 1
