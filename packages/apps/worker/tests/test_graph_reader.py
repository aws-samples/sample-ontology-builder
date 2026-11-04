from types import SimpleNamespace

from core.documents.evidence import document_graph_name
from knoria_worker import graph_reader


def test_reader_timings_distinguish_first_invocation_and_keep_project_filter(monkeypatch):
    monkeypatch.setenv("KNORIA_GRAPH_ENDPOINT", "endpoint")
    monkeypatch.setattr(graph_reader, "_COLD", True)
    queries = []

    def select(endpoint, query, *, timings):
        assert endpoint == "endpoint"
        queries.append(query)
        timings.update(connect_ms=2, response_wait_ms=7)
        return [{"value": {"value": "result"}}]

    monkeypatch.setattr(graph_reader.graph, "select", select)
    event = {
        "project_id": "p",
        "graphs": [document_graph_name("p", "ours", 1), document_graph_name("other", "secret", 1)],
        "words": ["term"],
    }
    first = graph_reader.handler(event, SimpleNamespace(aws_request_id="first"))
    second = graph_reader.handler(event, SimpleNamespace(aws_request_id="second"))
    assert first["bindings"] == second["bindings"]
    assert first["timings"]["cold_start"] is True
    assert second["timings"]["cold_start"] is False
    assert second["timings"]["module_import_ms"] == 0
    assert first["timings"]["lambda_request_id"] == "first"
    assert first["timings"]["connect_ms"] == 2
    assert first["timings"]["handler_ms"] >= 0
    assert all("ours" in query and "secret" not in query for query in queries)


def test_an_empty_read_does_not_connect(monkeypatch):
    monkeypatch.setattr(
        graph_reader.graph, "select", lambda *a, **kw: (_ for _ in ()).throw(AssertionError())
    )
    result = graph_reader.handler({"project_id": "p", "graphs": []}, None)
    assert result["bindings"] == []
    assert "connect_ms" not in result["timings"]
