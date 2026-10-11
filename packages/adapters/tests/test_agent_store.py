import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.agent_store import DynamoTurnRepository
from application.questions.agent_models import AgentTurn
from application.questions.agent_store import TurnChanged
from application.questions.question_store import AnsweredScope
from application.refusals import Refused


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="agent-test",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": key, "AttributeType": "S"}
                for key in ("PK", "SK", "GSI1PK", "GSI1SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "GSI1",
                    "Projection": {"ProjectionType": "ALL"},
                    "KeySchema": [
                        {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                        {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
                    ],
                }
            ],
        )
        yield DynamoTurnRepository("agent-test")


def turn(id, project="p", user="alice", request="test-request-0001"):
    now = datetime.now(UTC)
    return AgentTurn(
        id=id,
        project_id=project,
        user=user,
        request_id=request,
        conversation_id="c",
        question="어떤 지식이 있어?",
        model_id="global.anthropic.claude-sonnet-5-5",
        scope=AnsweredScope(),
        created_at=now,
        deadline=now + timedelta(minutes=15),
    )


def test_request_id_is_atomic_and_one_user_has_one_orchestrator_across_projects(store):
    first = store.create(turn("t1"))
    assert store.create(turn("t2")).id == first.id
    with pytest.raises(Refused) as denied:
        store.create(turn("t3", project="other", request="test-request-0002"))
    assert denied.value.status_code == 429
    store.create(turn("t4", user="bob"))
    assert [t.id for t in store.list("p", "c", "alice")] == ["t1"]
    assert [t.id for t in store.list("p", "c", "bob")] == ["t4"]
    assert store.list("other", "c", "alice") == []


def test_stale_writer_cannot_undo_cancel_and_completed_turn_releases_slot(store):
    first = store.create(turn("t1"))
    stale = store.get("p", "t1")
    first.cancel_requested = True
    store.save(first)
    with pytest.raises(TurnChanged):
        store.save(stale)
    assert store.get("p", "t1").cancel_requested
    first.status = "cancelled"
    store.save(first)
    assert store.create(turn("t2", request="test-request-0002")).id == "t2"


def test_concurrent_intake_only_admits_one_agent(store):
    """Four intakes each read the user's slot free before any of them writes it: the slot's
    conditional write admits one, the stale reads admit no second. moto applies a
    transaction without DynamoDB's isolation (two at once may both pass, CI 2026-10-11), so
    the writes are taken one at a time here: the condition is what is tested, DynamoDB's
    own isolation is what it relies on."""
    all_read = threading.Barrier(4)
    one_at_a_time = threading.Lock()

    def intake() -> DynamoTurnRepository:
        repo = DynamoTurnRepository("agent-test")
        get, write = repo._table.get_item, repo._client.transact_write_items

        def read(**request):
            found = get(**request)
            if request.get("Key", {}).get("SK") == "ACTIVE":
                all_read.wait(10)
            return found

        def written(**request):
            with one_at_a_time:
                return write(**request)

        repo._table.get_item = read
        repo._client.transact_write_items = written
        return repo

    repos = [intake() for _ in range(4)]

    def submit(index):
        try:
            return repos[index].create(turn(f"t{index}", request=f"test-request-{index:04}")).id
        except Refused:
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(submit, range(4)))
    assert len([result for result in outcomes if result]) == 1
