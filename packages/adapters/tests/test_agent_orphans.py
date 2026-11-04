"""Intake cannot strand a user's slot on a conversation that was never stored."""

from datetime import UTC, datetime, timedelta

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.agent_store import DynamoTurnRepository
from adapters.persistence.question_store import (
    DynamoConversationRepository,
    DynamoQuestionRepository,
)
from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from application.projects.repository import InMemoryProjectRepository, Project
from application.questions.agent_models import TurnInput
from application.questions.agent_service import AgentService
from application.questions.agent_store import CLAIM_SECONDS, InMemoryTurnRepository
from application.questions.question_store import (
    ConversationMissing,
    InMemoryConversationRepository,
    InMemoryQuestionRepository,
)
from application.refusals import Refused

TABLE = "agent-orphan-tests"


@pytest.fixture(params=["memory", "dynamo"])
def agent(request, monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        if request.param == "dynamo":
            boto3.client("dynamodb").create_table(
                TableName=TABLE,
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
            turns = DynamoTurnRepository(TABLE)
            conversations = DynamoConversationRepository(TABLE)
            questions = DynamoQuestionRepository(TABLE, InMemoryArtifactStore())
        else:
            turns = InMemoryTurnRepository()
            conversations = InMemoryConversationRepository()
            questions = InMemoryQuestionRepository()
        now = datetime.now(UTC)
        projects = InMemoryProjectRepository()
        for project in ("p", "other"):
            projects.create(Project(project, "Synthetic", "", now, now), "alice")
        yield AgentService(
            turns,
            projects,
            InMemoryKnowledgeRepository(),
            conversations,
            questions,
            ("global.anthropic.claude-sonnet-5-5",),
            relations=lambda _: {},
        )


def body(number=1, **kwargs):
    return TurnInput(
        request_id=f"orphan-request-{number:04d}", question="Read the policy.", **kwargs
    )


def orphan(agent, monkeypatch, *, old=True):
    # The turn's durable write lands, then the conversation write fails.
    with monkeypatch.context() as patch:
        patch.setattr(
            agent.conversations,
            "put",
            lambda _: (_ for _ in ()).throw(RuntimeError("conversation store unavailable")),
        )
        with pytest.raises(RuntimeError, match="unavailable"):
            agent.create("p", "alice", body())
    turn = agent.turns.requested("p", "alice", body().request_id)
    assert agent.conversations.get("p", turn.conversation_id) is None
    if old:
        turn.created_at = datetime.now(UTC) - timedelta(seconds=CLAIM_SECONDS + 1)
        agent.turns.save(turn)
    return turn


@pytest.mark.parametrize("conversation", [None, ""])
def test_empty_and_absent_conversation_are_one_new_request(agent, conversation):
    first = agent.create("p", "alice", body(conversation_id=conversation))
    assert agent.conversations.get("p", first.conversation_id).created_by == "alice"
    assert agent.questions.get("p", first.id) is not None
    again = agent.create("p", "alice", body(conversation_id="" if conversation is None else None))
    assert again.id == first.id
    assert len(agent.conversations.of_user("p", "alice")) == 1


def test_unknown_explicit_conversation_never_reserves_a_slot(agent):
    with pytest.raises(Refused):
        agent.create("p", "alice", body(conversation_id="missing"))
    assert agent.turns.requested("p", "alice", body().request_id) is None
    assert agent.turns.active("alice") is None


def test_next_request_recovers_old_orphan_and_releases_slot_across_projects(agent, monkeypatch):
    old = orphan(agent, monkeypatch)
    next_turn = agent.create("other", "alice", body(2))
    settled = agent.turns.get("p", old.id)
    assert settled.status == "failed" and not settled.cleanup_pending
    assert agent.conversations.get("p", old.conversation_id) is None
    assert agent.questions.get("p", old.id) is None
    assert agent.turns.active("alice").id == next_turn.id


def test_retry_of_old_orphan_finishes_it_without_recreating_conversation(agent, monkeypatch):
    old = orphan(agent, monkeypatch)
    again = agent.create("p", "alice", body())
    assert again.id == old.id and again.status == "failed" and not again.cleanup_pending
    assert agent.turns.active("alice") is None
    assert agent.conversations.get("p", old.conversation_id) is None
    assert agent.create("p", "alice", body(2)).id != old.id


def test_live_intake_without_its_conversation_is_not_reclaimed_by_retry(agent, monkeypatch):
    old = orphan(agent, monkeypatch, old=False)
    with pytest.raises(Refused) as refused:
        agent.create("p", "alice", body())
    assert refused.value.status_code == 409
    assert agent.turns.get("p", old.id).status == "queued"
    assert agent.turns.active("alice").id == old.id


def test_cancel_recovers_orphan_without_waiting_for_claim_window(agent, monkeypatch):
    old = orphan(agent, monkeypatch, old=False)
    cancelled = agent.cancel("p", old.id, "alice")
    assert cancelled.status == "cancelled" and not cancelled.cleanup_pending
    assert agent.turns.active("alice") is None
    assert agent.conversations.get("p", old.conversation_id) is None
    assert agent.cancel("p", old.id, "alice").status == "cancelled"


def test_transient_cleanup_lookup_failure_remains_retryable(agent, monkeypatch):
    old = orphan(agent, monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(
            agent.conversations,
            "get",
            lambda *_: (_ for _ in ()).throw(RuntimeError("temporary read error")),
        )
        with pytest.raises(RuntimeError, match="temporary"):
            agent.create("p", "alice", body(2))
    assert agent.turns.get("p", old.id).cleanup_pending
    assert agent.create("p", "alice", body(2)).id != old.id
    assert not agent.turns.get("p", old.id).cleanup_pending


def test_missing_conversation_during_projection_can_finish_cleanup(agent, monkeypatch):
    current = agent.create("p", "alice", body())
    current.status, current.cleanup_pending = "cancelled", True
    agent.turns.save(current)
    reads = 0

    def removed_between_read_and_write(*_):
        nonlocal reads
        reads += 1
        return object() if reads == 1 else None

    monkeypatch.setattr(agent.conversations, "get", removed_between_read_and_write)
    monkeypatch.setattr(
        agent,
        "project",
        lambda _: (_ for _ in ()).throw(ConversationMissing("p", current.conversation_id)),
    )
    assert not agent.settle(current).cleanup_pending
    assert agent.turns.active("alice") is None


def test_cleanup_does_not_hide_missing_conversation_about_another_resource(agent, monkeypatch):
    current = agent.create("p", "alice", body())
    current.status, current.cleanup_pending = "cancelled", True
    agent.turns.save(current)
    monkeypatch.setattr(
        agent, "project", lambda _: (_ for _ in ()).throw(ConversationMissing("other", "missing"))
    )
    with pytest.raises(ConversationMissing):
        agent.settle(current)
    assert agent.turns.get("p", current.id).cleanup_pending
