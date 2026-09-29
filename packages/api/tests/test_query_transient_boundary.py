"""A query the API asks of the worker fails there as it failed: transient or not, across
the Lambda. A worker of an earlier release says no kind: its words are read."""

import pytest

from knoria_api import analysis
from knoria_core.analysis.athena import QueryFailed


class Source:
    project_id, id = "project-1", "source-1"


def rebuilt(monkeypatch, body) -> QueryFailed:
    monkeypatch.setattr(analysis.lambdas, "call", lambda *a, **k: body)
    with pytest.raises(QueryFailed) as raised:
        analysis.worker_query("worker")(Source(), lambda _: None)("SELECT 1")
    return raised.value


def test_the_kind_the_worker_says_is_the_kind_the_api_raises(monkeypatch):
    # A query stopped queued: its words say nothing of the engine's load, its kind does.
    got = rebuilt(monkeypatch, {"failed": "query timed out after 240s", "transient": True})
    assert got.transient and str(got) == "query timed out after 240s"
    assert not rebuilt(monkeypatch, {"failed": "TOO_MANY_REQUESTS", "transient": False}).transient


def test_a_failure_from_a_worker_that_says_no_kind_is_read_by_its_words(monkeypatch):
    assert rebuilt(monkeypatch, {"failed": "TOO_MANY_REQUESTS: rate exceeded"}).transient
    assert not rebuilt(monkeypatch, {"failed": "COLUMN_NOT_FOUND: line 1:8"}).transient


@pytest.mark.parametrize("transient", [True, False])
def test_the_worker_says_the_kind_of_the_failure(monkeypatch, transient):
    from knoria_api.workers import analysis_worker

    class Runner:
        class sources:
            @staticmethod
            def get(project_id, source_id):
                return Source()

        @staticmethod
        def snapshot(project_id):
            return None

    def failing(source, consume, limit=None, *, policy=None):
        def query(sql):
            raise QueryFailed("query timed out after 240s", transient=transient)

        return query

    monkeypatch.setattr(analysis_worker, "_questions", lambda: Runner())
    monkeypatch.setattr(analysis_worker, "source_columns", lambda snapshot, source_id: {})
    monkeypatch.setattr(analysis_worker, "guard_sql", lambda sql, columns: None)
    monkeypatch.setattr(analysis_worker, "source_query", failing)

    got = analysis_worker._source_query(
        {"project_id": "project-1", "source_id": "source-1", "sql": "SELECT 1"}
    )

    assert got == {"failed": "query timed out after 240s", "transient": transient}
