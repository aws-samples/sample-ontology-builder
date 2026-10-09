from datetime import UTC, datetime

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.evaluation_store import DynamoEvaluationRepository
from application.artifacts import InMemoryArtifactStore
from application.knowledge.evaluation_models import (
    EvaluationCheck,
    EvaluationRun,
    ReferenceCase,
)
from application.knowledge.evaluation_store import EvaluationConflict


@pytest.fixture
def repository(monkeypatch):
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
