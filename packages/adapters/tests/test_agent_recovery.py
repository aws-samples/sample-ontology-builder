"""A turn's runner and the next intake, on the in-memory and the DynamoDB (moto) stores:
a live runner keeps its turn however its response is shown, and an ended turn's cleanup
(its data questions, its projection) is finished by whoever reads it next after a
failure (review 4f37d263e #3, #4). Time is a virtual clock, never slept."""

import asyncio
from datetime import UTC, timedelta
from datetime import datetime as RealDatetime
from types import SimpleNamespace
from unittest.mock import patch

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from adapters.persistence import agent_store as dynamo_module
from adapters.persistence.agent_store import DynamoTurnRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from application.projects.repository import InMemoryProjectRepository, Project
from application.questions import agent_loop as loop_module
from application.questions import agent_service as service_module
from application.questions import agent_store as store_module
from application.questions.agent_loop import AgentLoop, ModelReply
from application.questions.agent_models import TurnInput
from application.questions.agent_service import AgentService
from application.questions.agent_store import (
    LEASE_GRACE_SECONDS,
    UNFINISHED,
    InMemoryTurnRepository,
    TurnChanged,
)
from application.questions.question_store import (
    InMemoryConversationRepository,
    InMemoryQuestionRepository,
    Question,
)
from application.refusals import Refused

MODEL = "global.anthropic.claude-sonnet-5-5"


class Questions(InMemoryQuestionRepository):
    """Reads of `fail` raise once: a store failure between a turn's end and its cleanup."""

    fail = ""

    def get(self, project, id):
        if id == self.fail:
            self.fail = ""
            raise RuntimeError("the child's read failed once")
        return super().get(project, id)


@pytest.fixture(params=["memory", "dynamo"])
def kind(request, monkeypatch):
    if request.param == "memory":
        yield "memory"
        return
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="agent-recovery",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": key, "AttributeType": "S"} for key in ("PK", "SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield "dynamo"


def service(kind):
    now = RealDatetime.now(UTC)
    projects = InMemoryProjectRepository()
    projects.create(Project("p", "Project", "", now, now), "alice")
    return AgentService(
        InMemoryTurnRepository() if kind == "memory" else DynamoTurnRepository("agent-recovery"),
        projects,
        InMemoryKnowledgeRepository(),
        InMemoryConversationRepository(),
        Questions(),
        (MODEL,),
        relations=lambda _: {},
    )


def request(agent, number):
    return agent.create(
        "p",
        "alice",
        TurnInput(request_id=f"recovery-request-{number:04d}", question=f"질문 {number}"),
    )


def with_child(agent):
    turn = agent.claim(request(agent, 1))
    child = Question(
        id="child",
        project_id="p",
        conversation_id=turn.conversation_id,
        question="계산",
        asked_by="alice",
        asked_at=RealDatetime.now(UTC),
        status="running",
    )
    agent.questions.put(child)
    turn.question_ids.append(child.id)
    agent.save(turn)
    return turn, child.id


def silent(agent, turn):
    held = agent.turns.get("p", turn.id)
    held.lease_until = RealDatetime.now(UTC) - timedelta(seconds=LEASE_GRACE_SECONDS + 1)
    agent.turns.save(held)


def test_a_runner_streaming_hidden_document_prose_keeps_its_turn(kind):
    """The model streams a response over a document the whole time, its prose withheld
    until its checks pass; past the lease and its grace the runner is alive, so the next
    question is refused and the turn completes (review 4f37d263e #3)."""
    agent = service(kind)
    base = RealDatetime.now(UTC)

    class Clock(RealDatetime):
        current = base

        @classmethod
        def now(cls, tz=None):
            return cls.current if tz else cls.current.replace(tzinfo=None)

    async def scenario():
        turn = agent.claim(request(agent, 1))
        streaming, release = asyncio.Event(), asyncio.Event()

        class Model:
            calls = 0

            async def complete(self, *args, **kwargs):
                raise AssertionError("a streamed response was expected")

            async def stream(self, model_id, messages, schemas, output_tokens, on_text):
                self.calls += 1
                if self.calls == 1:
                    use = {"name": "read", "toolUseId": "read", "input": {}}
                    return ModelReply(content=[{"toolUse": use}])
                # Every gap is below the agent adapter's 60 s read timeout.
                for elapsed in (30, 60, 90, 120, 150, 181):
                    Clock.current = base + timedelta(seconds=elapsed)
                    await on_text("자료를 계속 정리하고 있습니다.")
                streaming.set()
                await release.wait()
                return ModelReply(content=[{"text": "자료 확인을 마쳤습니다."}])

        async def schemas():
            return [{"toolSpec": {"name": "read", "inputSchema": {"json": {}}}}]

        async def execute(t, call):
            t.source_revisions["doc"] = {"analysis_version": 1}
            return {"status": "read", "document_id": "doc", "text": "자료"}

        loop = AgentLoop(agent, Model(), SimpleNamespace(schemas=schemas, execute=execute))
        worker = asyncio.create_task(loop._run(turn))
        try:
            await asyncio.wait_for(streaming.wait(), 5)
            with pytest.raises(Refused) as refused:
                request(agent, 2)
            assert refused.value.status_code == 429
            assert not worker.done()
        finally:
            release.set()
            await asyncio.wait_for(worker, 5)
        return agent.turns.get("p", turn.id)

    with (
        patch.object(service_module, "datetime", Clock),
        patch.object(store_module, "datetime", Clock),
        patch.object(loop_module, "datetime", Clock),
        patch.object(dynamo_module, "datetime", Clock),
    ):
        ended = asyncio.run(scenario())
    assert ended.status == "completed"


def test_a_cleanup_cut_off_after_the_end_is_finished_by_the_retried_intake(kind):
    """The stalled turn's end was written, then reading its data question failed: the
    intake failed. Its retry finishes the cleanup before taking the question in
    (review 4f37d263e #4)."""
    agent = service(kind)
    old, child = with_child(agent)
    silent(agent, old)
    agent.questions.fail = child
    with pytest.raises(RuntimeError):
        request(agent, 2)
    assert agent.turns.get("p", old.id).status == "failed"
    assert request(agent, 2).id != old.id
    assert agent.questions.get("p", child).cancel_requested
    assert agent.questions.get("p", old.id).status == "failed"
    assert agent.turns.get("p", old.id).error == UNFINISHED


def test_a_cleanup_cut_off_after_the_end_is_finished_by_reading_the_turn(kind):
    agent = service(kind)
    old, child = with_child(agent)
    silent(agent, old)
    agent.questions.fail = child
    with pytest.raises(RuntimeError):
        request(agent, 2)
    assert agent.get("p", old.id, "alice").status == "failed"
    assert agent.questions.get("p", child).cancel_requested
    assert agent.questions.get("p", old.id).status == "failed"


def test_a_runner_s_own_end_cut_off_before_its_cleanup_is_finished_later(kind):
    """The same for a runner that ended its turn itself (AgentService.end)."""
    agent = service(kind)
    turn, child = with_child(agent)
    turn = agent.turns.get("p", turn.id)
    turn.status, turn.error = "failed", "실패"
    agent.questions.fail = child
    with pytest.raises(RuntimeError):
        agent.end(turn)
    assert request(agent, 2).id != turn.id
    assert agent.questions.get("p", child).cancel_requested
    assert agent.questions.get("p", turn.id).status == "failed"


def test_a_slot_release_cut_off_after_the_end_is_finished_by_the_retry():
    """DynamoDB: the cleanup's last write landed but releasing the slot failed once."""
    with patch.dict("os.environ", {"AWS_DEFAULT_REGION": "us-east-1"}), mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="agent-recovery",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": key, "AttributeType": "S"} for key in ("PK", "SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        agent = service("dynamo")
        old, child = with_child(agent)
        silent(agent, old)
        update = agent.turns._table.update_item
        failed = []

        def release_fails_once(**request):
            if request.get("UpdateExpression", "").startswith("REMOVE turn_id") and not failed:
                failed.append(True)
                raise ClientError(
                    {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": ""}},
                    "UpdateItem",
                )
            return update(**request)

        agent.turns._table.update_item = release_fails_once
        with pytest.raises(ClientError):
            request(agent, 2)
        assert request(agent, 2).id != old.id
        assert agent.questions.get("p", child).cancel_requested
        assert agent.questions.get("p", old.id).status == "failed"


def test_a_live_runner_is_never_cleaned_up_by_a_read(kind):
    agent = service(kind)
    turn, child = with_child(agent)
    assert agent.get("p", turn.id, "alice").status == "running"
    assert not agent.questions.get("p", child).cancel_requested
    with pytest.raises(TurnChanged):
        stale = turn.model_copy(update={"lease": "another"})
        agent.save(stale)


def test_a_cleanup_cut_off_is_finished_by_an_intake_past_the_turn_s_deadline(kind):
    """The retried intake comes only after the ended turn's deadline (and DynamoDB's slot
    margin) passed: its cleanup is finished all the same before the question is taken
    in, and a running turn past its deadline still holds nothing (review bc73f5177 #6)."""
    agent = service(kind)
    base = RealDatetime.now(UTC)

    class Clock(RealDatetime):
        current = base

        @classmethod
        def now(cls, tz=None):
            return cls.current if tz else cls.current.replace(tzinfo=None)

    with (
        patch.object(service_module, "datetime", Clock),
        patch.object(store_module, "datetime", Clock),
        patch.object(dynamo_module, "datetime", Clock),
    ):
        old, child = with_child(agent)
        Clock.current = old.lease_until + timedelta(seconds=LEASE_GRACE_SECONDS + 1)
        agent.questions.fail = child
        with pytest.raises(RuntimeError):
            request(agent, 2)
        assert agent.turns.get("p", old.id).cleanup_pending
        Clock.current = old.deadline + timedelta(seconds=121)
        assert agent.turns.active("alice").id == old.id
        new = request(agent, 2)
        assert new.id != old.id
        assert not agent.turns.get("p", old.id).cleanup_pending
        assert agent.questions.get("p", child).cancel_requested
        assert agent.questions.get("p", old.id).status == "failed"
        assert agent.turns.active("alice").id == new.id
        # Past its deadline a turn not ended holds no slot: a new one is taken in.
        claimed = agent.claim(new)
        Clock.current = claimed.deadline + timedelta(seconds=121)
        assert agent.turns.active("alice") is None
        assert request(agent, 3).id not in {old.id, new.id}
