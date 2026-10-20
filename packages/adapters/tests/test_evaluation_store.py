import json
from datetime import UTC, datetime

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.evaluation_store import DynamoEvaluationRepository
from application.artifacts import InMemoryArtifactStore
from application.knowledge.evaluation_models import (
    EvaluationAnswer,
    EvaluationCheck,
    EvaluationRun,
    ReferenceCase,
    ReferenceResult,
)
from application.knowledge.evaluation_store import EvaluationConflict


@pytest.fixture(params=["dynamo", "memory"])
def repository(monkeypatch, request):
    if request.param == "memory":
        from application.knowledge.evaluation_store import InMemoryEvaluationRepository

        yield InMemoryEvaluationRepository()
        return
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="evaluation-tests",
            BillingMode="PAY_PER_REQUEST",
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
        )
        yield DynamoEvaluationRepository("evaluation-tests", InMemoryArtifactStore())


def case(project="p"):
    return ReferenceCase(
        id="case-1",
        project_id=project,
        title="답변",
        question="결제 수",
        checks=[EvaluationCheck(kind="status", value="answered")],
        created_by="editor",
        updated_at=datetime.now(UTC),
    )


def test_project_isolation_and_optimistic_case_revision(repository):
    reference = case()
    repository.save_case(reference, 0)
    assert repository.case("other", reference.id) is None
    assert repository.cases("other") == []
    revised = reference.model_copy(update={"revision": 2, "title": "새 기준"})
    repository.save_case(revised, 1)
    with pytest.raises(EvaluationConflict):
        repository.save_case(revised, 1)
    assert repository.cases("p") == [revised]
    assert [c.revision for c in repository.case_history("p", reference.id)] == [2, 1]
    assert repository.case_history("other", reference.id) == []


def test_run_is_claimed_once_and_captured_cases_are_not_reread(repository):
    reference = case()
    repository.save_case(reference, 0)
    run = EvaluationRun(
        id="run1",
        project_id="p",
        requested_by="editor",
        created_at=datetime.now(UTC),
        base_version=1,
        model_id="test",
        candidate_model_id="test",
        cases=[reference],
        today=datetime.now(UTC).date(),
    )
    repository.create_run(run)
    assert repository.get_run("other", run.id) is None
    assert repository.claim_run("p", run.id)
    assert not repository.fail_queued("p", run.id, "late start failure")
    assert not repository.claim_run("p", run.id)
    captured = repository.get_run("p", run.id)
    assert captured.status == "running" and captured.started_at is not None
    repository.save_case(reference.model_copy(update={"revision": 2, "title": "새 기준"}), 1)
    assert captured.cases[0].title == "답변"
    captured.status = "completed"
    repository.save_run(captured)
    assert repository.runs("p")[0].status == "completed"


def run(id="run1"):
    return EvaluationRun(
        id=id,
        project_id="p",
        requested_by="editor",
        created_at=datetime.now(UTC),
        base_version=1,
        model_id="test",
        candidate_model_id="test",
        cases=[case()],
        today=datetime.now(UTC).date(),
        max_scan_bytes=100,
    )


def make_expired(repository, captured):
    from datetime import timedelta

    past = datetime.now(UTC) - timedelta(seconds=1)
    if hasattr(repository, "_table"):
        repository._table.update_item(
            Key={"PK": "PROJECT#p", "SK": f"EVALRUN#{captured.id}"},
            UpdateExpression="SET lease_until=:past",
            ExpressionAttributeValues={":past": past.isoformat()},
        )
        repository._table.update_item(
            Key={"PK": "PROJECT#p", "SK": "EVALACTIVE#run"},
            UpdateExpression="SET #u=:past",
            ExpressionAttributeNames={"#u": "until"},
            ExpressionAttributeValues={":past": int(past.timestamp())},
        )
    else:
        repository._runs[("p", captured.id)].lease_until = past


def test_a_project_has_one_active_run_and_cancellation_releases_a_queued_slot(repository):
    repository.create_run(run())
    with pytest.raises(EvaluationConflict):
        repository.create_run(run("second"))
    repository.cancel("p", "run1")
    assert repository.get_run("p", "run1").status == "cancelled"
    repository.create_run(run("second"))
    assert repository.claim_run("p", "second")


def test_lost_workers_are_persistently_interrupted_and_old_owners_cannot_write(repository):
    from application.knowledge.evaluation_models import CaseProgress

    repository.create_run(run())
    repository.claim_run("p", "run1")
    old = repository.get_run("p", "run1")
    old.reserved_bytes = 40
    repository.budget(old)
    # A worker's own write (each wave's) leaves the reason column empty while it runs.
    repository.save_run(old)
    make_expired(repository, old)
    expired = repository.get_run("p", "run1")
    assert expired.status == "interrupted" and expired.unknown_bytes == 40
    # Why is kept with it: a later read, and the run list, say it too (not "").
    again = repository.get_run("p", "run1")
    assert again.status == "interrupted" and again.error == expired.error != ""
    assert "멈췄습니다" in again.error
    assert repository.runs("p")[0].error == expired.error
    repository.resume("p", "run1")
    assert repository.claim_run("p", "run1")
    with pytest.raises(EvaluationConflict):
        repository.save_checkpoint(old, "case-1", CaseProgress())
    assert repository.get_run("p", "run1").lease_token != old.lease_token


def test_cancel_during_an_answer_cannot_be_overwritten_by_a_completed_worker(repository):
    repository.create_run(run())
    repository.claim_run("p", "run1")
    old = repository.get_run("p", "run1")
    repository.cancel("p", "run1")
    assert repository.stopped(old)
    old.status = "completed"
    repository.save_run(old)
    assert repository.get_run("p", "run1").status == "cancelled"


def test_case_capacity_is_reserved_atomically(repository, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from adapters.persistence import evaluation_store as dynamo
    from application.knowledge import evaluation_store as memory

    monkeypatch.setattr(dynamo, "CASE_LIMIT", 1)
    monkeypatch.setattr(memory, "CASE_LIMIT", 1)

    def save(index):
        try:
            repository.save_case(case().model_copy(update={"id": f"case-{index}"}), 0)
            return True
        except EvaluationConflict:
            return False

    if hasattr(repository, "_transaction"):
        # DynamoDB evaluates a transaction's conditions atomically; moto does not between
        # threads (two may both pass, as CI saw once on 19db8860). Run against moto, the
        # condition is what is proven: the second reservation, made after the first, is
        # refused.
        outcomes = [save(0), save(1)]
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(save, range(2)))
    assert outcomes.count(True) == 1
    assert repository.case_count("p") == 1


def test_cancellation_winning_between_a_worker_read_and_write_stays_cancelled(
    repository, monkeypatch
):
    repository.create_run(run())
    repository.claim_run("p", "run1")
    captured = repository.get_run("p", "run1")
    captured.status = "completed"
    if hasattr(repository, "_transaction"):
        original = repository._transaction
        raced = []

        def transaction(actions):
            if not raced and any(
                "metadata=:metadata" in a.get("Update", {}).get("UpdateExpression", "")
                for a in actions
            ):
                raced.append(True)
                repository.cancel("p", "run1")
            return original(actions)

        monkeypatch.setattr(repository, "_transaction", transaction)
    else:
        # The in-memory implementation holds its lock through the read and write.
        repository.cancel("p", "run1")
    repository.save_run(captured)
    assert repository.get_run("p", "run1").status == "cancelled"


def test_saving_run_metadata_does_not_walk_or_rewrite_completed_results(repository, monkeypatch):
    captured = run()
    captured.cases = [case().model_copy(update={"id": f"case-{i}"}) for i in range(30)]
    repository.create_run(captured)
    repository.claim_run("p", captured.id)
    captured = repository.get_run("p", captured.id)
    reads, writes = [], []
    if hasattr(repository, "_get"):
        get = repository._get

        def recording_get(project, kind, id):
            reads.append(kind)
            return get(project, kind, id)

        monkeypatch.setattr(repository, "_get", recording_get)
    save_result = repository.save_result

    def recording_save(run, result):
        writes.append(result.case_id)
        return save_result(run, result)

    monkeypatch.setattr(repository, "save_result", recording_save)
    for c in captured.cases:
        result = ReferenceResult(
            case_id=c.id,
            revision=1,
            title=c.title,
            before=EvaluationAnswer(status="answered", verdict="passed"),
        )
        repository.save_result(captured, result)
        captured.results.append(result)
        before_metadata = len(reads)
        repository.save_run(captured)
        assert reads[before_metadata:] in ([], ["EVALRUN"])
    assert writes == [c.id for c in captured.cases]
    assert sum(kind.startswith("EVALRESULT#") for kind in reads) <= len(captured.cases)
    assert len(reads) <= 2 * len(captured.cases)
    assert len(repository.get_run("p", captured.id).results) == len(captured.cases)


def test_appending_results_is_not_a_second_result_storage_path(repository):
    repository.create_run(run())
    repository.claim_run("p", "run1")
    captured = repository.get_run("p", "run1")
    captured.results.append(
        ReferenceResult(
            case_id="case-1",
            revision=1,
            title="not saved",
            before=EvaluationAnswer(status="answered"),
        )
    )
    repository.save_run(captured)
    assert repository.get_run("p", "run1").results == []


def test_accepted_ask_backs_are_kept_beside_the_case_where_an_older_reader_does_not_look(
    repository,
):
    """A release before accepts_clarification refuses a case field it does not know: the
    stored case, run inputs and import draft hold it beside the case, read back whole
    (scripts/rollback_check.py reads them with that release)."""
    from adapters.persistence.evaluation_import_store import DynamoImportRepository
    from application.knowledge.evaluation_import_models import (
        DraftReference,
        ImportDraft,
        ImportSession,
    )

    accepting = case().model_copy(update={"accepts_clarification": ["지역", "기간"]})
    repository.save_case(accepting, 0)
    assert repository.case("p", accepting.id) == accepting
    assert repository.cases("p") == [accepting]
    assert repository.case_history("p", accepting.id) == [accepting]
    captured = run()
    captured.cases = [accepting]
    repository.create_run(captured)
    assert repository.get_run("p", captured.id).cases == [accepting]
    if isinstance(repository, DynamoEvaluationRepository):
        table = boto3.resource("dynamodb").Table("evaluation-tests")
        item = table.get_item(Key={"PK": "PROJECT#p", "SK": f"EVALCASE#{accepting.id}"})["Item"]
        assert "accepts_clarification" not in json.loads(item["case"])
        assert item["accepts_clarification"] == ["지역", "기간"]
        artifacts = repository._artifacts
        inputs = json.loads(
            artifacts.get_json(f"{repository._prefix('p', captured.id)}/inputs.json")
        )
        assert "accepts_clarification" not in inputs["cases"][0]
        assert inputs["accepts_clarification"] == {accepting.id: ["지역", "기간"]}
        imports = DynamoImportRepository("evaluation-tests", artifacts)
        now = datetime.now(UTC)
        session = ImportSession(
            id="import-1",
            project_id="p",
            user="editor",
            created_at=now,
            updated_at=now,
            drafts=[
                ImportDraft(
                    id="draft-1",
                    reference=DraftReference(
                        question="지역별 매출", accepts_clarification=["지역"]
                    ),
                )
            ],
        )
        imports.save(session, 0)
        read = imports.get("p", "import-1")
        assert read.drafts[0].reference.accepts_clarification == ["지역"]
        body = json.loads(
            artifacts.get_json(
                table.get_item(Key={"PK": "PROJECT#p", "SK": "EVALIMPORT#import-1"})["Item"]["body"]
            )
        )
        assert "accepts_clarification" not in body["drafts"][0]["reference"]
        assert body["drafts"][0]["accepts_clarification"] == ["지역"]
