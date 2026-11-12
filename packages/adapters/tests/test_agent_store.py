import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.agent_store import DynamoTurnRepository
from application.analysis.deadlines import START_FAILED
from application.questions.agent_models import AgentTurn
from application.questions.agent_store import (
    CLAIM_SECONDS,
    LEASE_GRACE_SECONDS,
    UNFINISHED,
    InMemoryTurnRepository,
    TurnChanged,
    supersede_stalled,
)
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


@pytest.fixture(params=["memory", "dynamo"])
def repo(request):
    """The in-memory stand-in and the DynamoDB store, held to the same slot behaviour."""
    if request.param == "memory":
        return InMemoryTurnRepository()
    return request.getfixturevalue("store")


def turn(id, project="p", user="alice", request="test-request-0001", age=0):
    now = datetime.now(UTC) - timedelta(seconds=age)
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


PAST_WINDOW = CLAIM_SECONDS + 5


def settled(repo, ended):
    """What AgentService.settle writes last, its cleanup done: the slot is released."""
    ended.cleanup_pending = False
    repo.save(ended)


def claimed(repo, id, project="p"):
    held = repo.get(project, id)
    held.status, held.lease = "running", "lease"
    held.lease_until = datetime.now(UTC) + timedelta(seconds=120)
    repo.save(held)
    return held


def test_a_turn_no_runner_started_gives_up_the_slot_after_the_claim_window(repo):
    repo.create(turn("t1", age=PAST_WINDOW))
    with pytest.raises(Refused):
        repo.create(turn("t2", project="other", request="test-request-0002"))
    ended = supersede_stalled(repo, "alice", datetime.now(UTC))
    assert ended is not None and ended.id == "t1"
    assert repo.get("p", "t1").status == "failed"
    assert repo.get("p", "t1").error == START_FAILED
    # Ended, its cleanup still to do (AgentService.settle): it holds the slot till then,
    # and the next supersede hands it back for that cleanup.
    assert repo.active("alice").id == "t1"
    assert supersede_stalled(repo, "alice", datetime.now(UTC)).id == "t1"
    with pytest.raises(Refused):
        repo.create(turn("t2", project="other", request="test-request-0002"))
    settled(repo, ended)
    assert repo.active("alice") is None
    assert repo.create(turn("t2", project="other", request="test-request-0002")).id == "t2"
    assert repo.active("alice").id == "t2"
    # The same question asked again is still the turn it was, never a second one.
    assert repo.create(turn("t3", request="test-request-0001")).id == "t1"


def test_an_unstarted_turn_keeps_the_slot_within_the_claim_window(repo):
    repo.create(turn("t1", age=CLAIM_SECONDS - 30))
    assert supersede_stalled(repo, "alice", datetime.now(UTC)) is None
    assert repo.get("p", "t1").status == "queued"
    with pytest.raises(Refused) as denied:
        repo.create(turn("t2", request="test-request-0002"))
    assert denied.value.status_code == 429


def test_a_claimed_turn_holds_the_slot_past_the_claim_window(repo):
    """Claiming makes the turn the slot's for its whole deadline: a running turn (and
    one waiting on its reader) is never superseded, however long since it was taken in."""
    repo.create(turn("t1", age=PAST_WINDOW))
    held = claimed(repo, "t1")
    assert supersede_stalled(repo, "alice", datetime.now(UTC)) is None
    held.status = "waiting"
    repo.save(held)
    assert supersede_stalled(repo, "alice", datetime.now(UTC)) is None
    assert repo.get("p", "t1").status == "waiting"
    with pytest.raises(Refused):
        repo.create(turn("t2", request="test-request-0002"))


def test_a_claim_between_the_read_and_the_supersede_keeps_the_running_turn(repo, monkeypatch):
    repo.create(turn("t1", age=PAST_WINDOW))
    read = repo.active

    def claimed_after_read(user):
        seen = read(user)
        claimed(repo, "t1")
        return seen

    monkeypatch.setattr(repo, "active", claimed_after_read)
    assert supersede_stalled(repo, "alice", datetime.now(UTC)) is None
    monkeypatch.undo()
    assert repo.get("p", "t1").status == "running"
    with pytest.raises(Refused):
        repo.create(turn("t2", request="test-request-0002"))


def test_two_intakes_superseding_the_same_turn_admit_one(repo, monkeypatch):
    """Both read the unstarted turn before either writes: one ends it, the other's write
    of its read is refused, and the slot's conditional write admits one of the two."""
    repo.create(turn("t1", age=PAST_WINDOW))
    reads = [repo.active("alice"), repo.active("alice")]
    monkeypatch.setattr(repo, "active", lambda user: reads.pop(0))
    now = datetime.now(UTC)
    outcomes = [supersede_stalled(repo, "alice", now) for _ in range(2)]
    monkeypatch.undo()
    assert [bool(o) for o in outcomes] == [True, False]
    settled(repo, outcomes[0])
    admitted = []
    for index in (2, 3):
        try:
            admitted.append(repo.create(turn(f"t{index}", request=f"test-request-000{index}")).id)
        except Refused as refused:
            assert refused.status_code == 429
    assert admitted == ["t2"]
    assert repo.active("alice").id == "t2"


def lapsed(repo, id, seconds, project="p"):
    """The turn's runner last renewed its lease so that it ran out `seconds` ago."""
    held = repo.get(project, id)
    held.lease_until = datetime.now(UTC) - timedelta(seconds=seconds)
    repo.save(held)
    return held


def test_a_turn_whose_runner_went_silent_gives_up_the_slot_after_the_lease_grace(repo):
    repo.create(turn("t1"))
    claimed(repo, "t1")
    lapsed(repo, "t1", LEASE_GRACE_SECONDS + 5)
    with pytest.raises(Refused):
        repo.create(turn("t2", request="test-request-0002"))
    ended = supersede_stalled(repo, "alice", datetime.now(UTC))
    assert ended is not None and ended.id == "t1"
    assert (repo.get("p", "t1").status, repo.get("p", "t1").error) == ("failed", UNFINISHED)
    settled(repo, ended)
    assert repo.create(turn("t2", request="test-request-0002")).id == "t2"


def test_a_lapsed_lease_within_the_grace_keeps_the_slot(repo):
    repo.create(turn("t1"))
    claimed(repo, "t1")
    held = lapsed(repo, "t1", LEASE_GRACE_SECONDS - 20)
    held.status = "waiting"
    repo.save(held)
    assert supersede_stalled(repo, "alice", datetime.now(UTC)) is None
    assert repo.get("p", "t1").status == "waiting"
    with pytest.raises(Refused):
        repo.create(turn("t2", request="test-request-0002"))


def test_a_runner_renewing_between_the_read_and_the_supersede_keeps_its_turn(repo, monkeypatch):
    repo.create(turn("t1"))
    claimed(repo, "t1")
    lapsed(repo, "t1", LEASE_GRACE_SECONDS + 5)
    read = repo.active

    def renewed_after_read(user):
        seen = read(user)
        claimed(repo, "t1")  # the live runner's checkpoint renews the lease
        return seen

    monkeypatch.setattr(repo, "active", renewed_after_read)
    assert supersede_stalled(repo, "alice", datetime.now(UTC)) is None
    monkeypatch.undo()
    assert repo.get("p", "t1").status == "running"
    with pytest.raises(Refused):
        repo.create(turn("t2", request="test-request-0002"))


def test_a_runner_superseded_while_silent_cannot_write_over_the_end(repo):
    repo.create(turn("t1"))
    runner = claimed(repo, "t1")
    lapsed(repo, "t1", LEASE_GRACE_SECONDS + 5)
    runner = repo.get("p", "t1")
    assert supersede_stalled(repo, "alice", datetime.now(UTC)) is not None
    runner.lease_until = datetime.now(UTC) + timedelta(seconds=120)
    with pytest.raises(TurnChanged):
        repo.save(runner)
    assert repo.get("p", "t1").status == "failed"
