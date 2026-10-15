"""A query the API asks of the worker fails there as it failed: transient or not, across
the Lambda. A worker of an earlier release says no kind: its words are read."""

import pytest

from adapters.execution import analysis as execution_analysis
from adapters.warehouse import analysis as warehouse_analysis
from core.analysis.athena import QueryFailed


class Source:
    project_id, id = "project-1", "source-1"


def rebuilt(monkeypatch, body) -> QueryFailed:
    monkeypatch.setattr(execution_analysis.lambdas, "call", lambda *a, **k: body)
    with pytest.raises(QueryFailed) as raised:
        execution_analysis.worker_query("worker")(Source(), lambda _: None)("SELECT 1")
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
    from knoria_worker import analysis_worker

    class Runner:
        class sources:
            @staticmethod
            def get(project_id, source_id):
                return Source()

        @staticmethod
        def snapshot(project_id):
            return None

    def failing(source, consume, limit=None, *, policy=None, stop=None):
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

    assert got == {
        "failed": "query timed out after 240s",
        "transient": transient,
        "scanned_bytes": 0,
        "billing_known": False,
    }


def test_a_query_stopped_at_its_cap_is_counted_for_what_it_scanned_on_each_side(monkeypatch):
    """Stopped while it ran for scanning past its cap, a query answered nothing and was
    billed what it had scanned: the worker says how much, and the API and the worker's own
    runs count it, never as nothing."""
    from core.analysis.athena import ScanStopped
    from knoria_worker import analysis_worker

    # The worker: run where it is, and said across the Lambda.
    monkeypatch.setattr(warehouse_analysis, "session_for", lambda source, policy: None)
    monkeypatch.setattr(warehouse_analysis, "target_for", lambda source, settings: None)
    monkeypatch.setattr(warehouse_analysis, "get_settings", lambda: None)

    def stopped(*args, **kwargs):
        raise ScanStopped("쿼리가 스캔 상한을 넘어 멈췄습니다.", 7)

    monkeypatch.setattr(warehouse_analysis, "run_query", stopped)
    counted: list[int] = []
    with pytest.raises(ScanStopped):
        warehouse_analysis.source_query(Source(), counted.append, 5)("SELECT 1")
    assert counted == [7]

    class Runner:
        class sources:
            @staticmethod
            def get(project_id, source_id):
                return Source()

        @staticmethod
        def snapshot(project_id):
            return None

    monkeypatch.setattr(analysis_worker, "_questions", lambda: Runner())
    monkeypatch.setattr(analysis_worker, "source_columns", lambda snapshot, source_id: {})
    monkeypatch.setattr(analysis_worker, "guard_sql", lambda sql, columns: None)
    monkeypatch.setattr(analysis_worker, "source_query", warehouse_analysis.source_query)
    said = analysis_worker._source_query(
        {"project_id": "project-1", "source_id": "source-1", "sql": "SELECT 1"}
    )
    assert said["stopped_bytes"] == 7 and said["transient"] is False

    # The API: what the worker said, counted, and raised as the stop it was.
    monkeypatch.setattr(execution_analysis.lambdas, "call", lambda *a, **k: said)
    counted.clear()
    with pytest.raises(ScanStopped) as raised:
        execution_analysis.worker_query("worker")(Source(), counted.append)("SELECT 1")
    assert counted == [7] and raised.value.scanned_bytes == 7


def test_a_query_stopped_at_its_time_is_counted_for_what_it_scanned_on_each_side(monkeypatch):
    """Every byte a query we started scanned is charged: one stopped at its timeout, or
    failed after reading, as one stopped at its cap is (2026-10-06)."""
    from knoria_worker import analysis_worker

    monkeypatch.setattr(warehouse_analysis, "session_for", lambda source, policy: None)
    monkeypatch.setattr(warehouse_analysis, "target_for", lambda source, settings: None)
    monkeypatch.setattr(warehouse_analysis, "get_settings", lambda: None)

    def timed_out(*args, **kwargs):
        raise QueryFailed("query timed out after 240s", transient=True, scanned_bytes=9)

    monkeypatch.setattr(warehouse_analysis, "run_query", timed_out)
    counted: list[int] = []
    with pytest.raises(QueryFailed):
        warehouse_analysis.source_query(Source(), counted.append, 5)("SELECT 1")
    assert counted == [9]

    class Runner:
        class sources:
            @staticmethod
            def get(project_id, source_id):
                return Source()

        @staticmethod
        def snapshot(project_id):
            return None

    monkeypatch.setattr(analysis_worker, "_questions", lambda: Runner())
    monkeypatch.setattr(analysis_worker, "source_columns", lambda snapshot, source_id: {})
    monkeypatch.setattr(analysis_worker, "guard_sql", lambda sql, columns: None)
    monkeypatch.setattr(analysis_worker, "source_query", warehouse_analysis.source_query)
    said = analysis_worker._source_query(
        {"project_id": "project-1", "source_id": "source-1", "sql": "SELECT 1"}
    )
    assert said["scanned_bytes"] == 9 and "stopped_bytes" not in said

    monkeypatch.setattr(execution_analysis.lambdas, "call", lambda *a, **k: said)
    counted.clear()
    with pytest.raises(QueryFailed) as raised:
        execution_analysis.worker_query("worker")(Source(), counted.append)("SELECT 1")
    assert counted == [9] and raised.value.scanned_bytes == 9 and raised.value.transient


@pytest.mark.parametrize("known", [True, False])
def test_billing_certainty_survives_worker_boundary(monkeypatch, known):
    from knoria_worker import analysis_worker

    runner = type(
        "Runner",
        (),
        {
            "sources": type("Sources", (), {"get": staticmethod(lambda *_: Source())}),
            "snapshot": staticmethod(lambda _: None),
        },
    )()
    monkeypatch.setattr(analysis_worker, "_questions", lambda: runner)
    monkeypatch.setattr(analysis_worker, "source_columns", lambda *_: {})
    monkeypatch.setattr(analysis_worker, "guard_sql", lambda *_: None)

    def factory(*args, **kwargs):
        def query(sql):
            raise QueryFailed("failed", scanned_bytes=30, billing_known=known)

        return query

    monkeypatch.setattr(analysis_worker, "source_query", factory)
    body = analysis_worker._source_query({"project_id": "p", "source_id": "s", "sql": "SELECT 1"})
    error = rebuilt(monkeypatch, body)
    assert error.billing_known is known and error.scanned_bytes == 30
    assert not rebuilt(monkeypatch, {"failed": "old worker", "scanned_bytes": 0}).billing_known


def test_worker_guard_refusal_is_known_zero_without_starting_a_query(monkeypatch):
    from types import SimpleNamespace

    from knoria_worker import analysis_worker

    monkeypatch.setattr(
        analysis_worker,
        "_questions",
        lambda: SimpleNamespace(
            sources=SimpleNamespace(get=lambda *_: Source()),
            snapshot=lambda _: None,
        ),
    )
    monkeypatch.setattr(analysis_worker, "source_columns", lambda *_: {})

    def refuse(*_):
        raise ValueError("column denied")

    monkeypatch.setattr(analysis_worker, "guard_sql", refuse)
    monkeypatch.setattr(analysis_worker, "source_query", lambda *_: pytest.fail("query started"))
    body = analysis_worker._source_query({"project_id": "p", "source_id": "s", "sql": "SELECT 1"})
    assert body == {"failed": "column denied", "billing_known": True, "scanned_bytes": 0}
