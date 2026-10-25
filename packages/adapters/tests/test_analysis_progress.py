from concurrent.futures import ThreadPoolExecutor
from threading import RLock

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.analysis_progress import DynamoProgressRepository
from adapters.persistence.analysis_store import DynamoAnalysisRepository
from application.analysis.progress import InMemoryProgressRepository, Reporter
from application.analysis.round_reads import RoundPaused
from application.artifacts import InMemoryArtifactStore
from core.analysis.athena import QueryResult


@pytest.fixture(params=["memory", "dynamo"])
def progress(request, monkeypatch):
    if request.param == "memory":
        yield InMemoryProgressRepository()
        return
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="progress-test",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        repo = DynamoProgressRepository("progress-test")
        # Moto snapshots its whole table for a transaction and is not thread safe.
        # Serialize individual service requests, as DynamoDB does atomically, while
        # keeping the read -> conditional write race in the repository under test.
        lock = RLock()
        call = repo._table.meta.client._make_api_call

        def atomic(*args, **kwargs):
            with lock:
                return call(*args, **kwargs)

        monkeypatch.setattr(repo._table.meta.client, "_make_api_call", atomic)
        yield repo


def test_parallel_and_replayed_units_count_once_and_never_regress(progress):
    progress.begin("p", "r", "profile", "tables", 30)

    def record(i):
        key = str(i % 30)
        progress.record("p", "r", "profile", key, "running")
        progress.record("p", "r", "profile", key, "completed")
        progress.record("p", "r", "profile", key, "failed")  # a late duplicate failure

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(record, range(60)))
    progress.finish("p", "r", "profile", "completed")
    [step] = progress.steps("p", "r")
    assert (step.started, step.completed, step.failed, step.total) == (30, 30, 0, 30)
    assert step.state == "completed"
    revision = step.revision
    record(1)
    assert progress.steps("p", "r")[0].revision == revision
    assert progress.steps("other", "r") == []
    assert progress.steps("p", "other") == []


def test_round_resume_keeps_completed_work_and_an_unknown_total(progress):
    report = Reporter(progress, "p", "r")
    reads = []
    pause = [True]

    def query(sql):
        reads.append(sql)
        if sql == "SELECT 2" and pause:
            raise RoundPaused()
        return QueryResult([], [], 0)

    observed = report.query(query)
    with pytest.raises(RoundPaused), report.phase("verify_metrics"):
        observed("SELECT 1")
        observed("SELECT 2")
    [step] = progress.steps("p", "r")
    assert (step.completed, step.started, step.total, step.state) == (1, 2, None, "waiting")
    pause.clear()
    with report.phase("verify_metrics"):
        observed("SELECT 1")
        observed("SELECT 2")
    [step] = progress.steps("p", "r")
    assert (step.completed, step.started, step.failed, step.state) == (2, 2, 0, "completed")


def test_successful_retry_replaces_failure_without_double_counting(progress):
    progress.begin("p", "r", "interpret", "tables", 1)
    progress.record("p", "r", "interpret", "one", "failed")
    progress.record("p", "r", "interpret", "one", "completed")
    [step] = progress.steps("p", "r")
    assert (step.started, step.completed, step.failed) == (1, 1, 0)


def test_progress_is_invisible_to_old_analysis_list_readers(progress):
    if not isinstance(progress, DynamoProgressRepository):
        return
    progress.begin("p", "r", "profile", "tables", 1)
    progress.record("p", "r", "profile", "one", "completed")
    assert DynamoAnalysisRepository("progress-test", InMemoryArtifactStore()).list("p", "s") == []


def test_an_observation_failure_does_not_fail_or_repeat_a_query():
    class Unavailable(InMemoryProgressRepository):
        def record(self, *args):
            raise OSError("store unavailable")

    called = []
    report = Reporter(Unavailable(), "p", "r")
    with report.phase("verify_metrics"):
        answer = report.query(lambda sql: called.append(sql) or QueryResult([], [], 0))("SELECT 1")
    assert answer.rows == []
    assert called == ["SELECT 1"]


def test_a_phase_not_yet_written_is_not_written_and_one_not_known_is_not_read(progress):
    # scope_coverage (2026-10-21) is read by this release and written from the next: a
    # release before it fails reading a step of a phase it does not know.
    from application.analysis.progress import UNWRITTEN

    report = Reporter(progress, "p", "r")
    with report.phase("definition_pairs"):
        pass
    with report.phase("scope_coverage"):
        report.query(lambda sql: QueryResult([], [], 0))("SELECT 1")
    assert "scope_coverage" in UNWRITTEN
    assert [s.phase for s in progress.steps("p", "r")] == ["definition_pairs"]
    if isinstance(progress, DynamoProgressRepository):
        # A later release's phase: not shown, never a failed read.
        progress._table.put_item(
            Item={
                **progress._key("p", "r", "STEP#later"),
                "phase": "later",
                "unit": "queries",
                "state": "running",
                "revision": 1,
                "updated_at": "2026-10-21T00:00:00+00:00",
            }
        )
        assert [s.phase for s in progress.steps("p", "r")] == ["definition_pairs"]
