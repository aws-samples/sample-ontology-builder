"""Removing a duplicate read never removes the check at a dispatch boundary."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from mcp_contract.agent import ModelTools
from mcp_contract.client import McpCallError

from application.questions.agent_models import AgentTurn, ToolCall
from application.questions.question_intake import ClarificationReply
from application.questions.question_store import AnsweredScope
from application.refusals import Refused


class Client:
    def __init__(self, *, waiting=False):
        self.calls = []
        self.waiting = waiting

    @asynccontextmanager
    async def watch(self, *args):
        yield self

    async def wait(self, *args):
        raise AssertionError("The simulated answer is terminal")

    async def call(self, name, **args):
        self.calls.append((name, args))
        if self.waiting:
            raise McpCallError(429, "Both question slots are occupied")
        return {"question_id": "answer", "status": "answered", "rows": []}


def setup(name, *, deny_at=0, waiting=False):
    now = datetime.now(UTC)
    turn = AgentTurn(
        id="turn",
        project_id="project",
        user="reader",
        request_id="dispatch-test-01",
        conversation_id="conversation",
        question="Count records",
        model_id="test",
        created_at=now,
        deadline=now + timedelta(minutes=1),
        scope=AnsweredScope(),
    )
    call = ToolCall(id="call", name=name, arguments={}, question_id="answer")
    if name == "ask":
        call.arguments = {"question": "Count records"}
    elif name == "reply":
        turn.reply = ClarificationReply(option=0, remember=False)
        turn.reply_to = "pending-choice"
        call.id = "user-reply"
    client = Client(waiting=waiting)
    checks = []

    async def check(turn):
        checks.append(1)
        if len(checks) == deny_at:
            raise Refused(403, "The reader's scope changed")

    async def checkpoint(turn):
        pass

    tools = ModelTools(client, lambda call: None, check, checkpoint, poll_seconds=0)
    tools._specs = {name: {"toolSpec": {"name": name, "inputSchema": {"json": {"type": "object"}}}}}
    return tools, turn, call, client, checks


@pytest.mark.parametrize("name", ["ask", "reply"])
def test_data_call_checks_at_dispatch_and_before_reading_the_answer(name):
    async def scenario():
        tools, turn, call, client, checks = setup(name)
        result = await tools.execute(turn, call)
        assert result["status"] == "answered"
        assert [name for name, args in client.calls] == [name, "get_question"]
        assert len(checks) == 2
        assert turn.question_ids == ["answer"]

    asyncio.run(scenario())


@pytest.mark.parametrize("name", ["ask", "reply", "list_metrics"])
def test_denied_reader_never_dispatches_a_tool(name):
    async def scenario():
        tools, turn, call, client, checks = setup(name, deny_at=1)
        with pytest.raises(Refused):
            await tools.execute(turn, call)
        assert client.calls == [] and len(checks) == 1
        assert turn.question_ids == []

    asyncio.run(scenario())


@pytest.mark.parametrize("name", ["ask", "reply"])
def test_admission_retry_rechecks_before_sending_the_next_post(name):
    async def scenario():
        tools, turn, call, client, checks = setup(name, deny_at=2, waiting=True)
        with pytest.raises(Refused):
            await tools.execute(turn, call)
        assert [name for name, args in client.calls] == [name]
        assert len(checks) == 2 and turn.question_ids == []

    asyncio.run(scenario())


@pytest.mark.parametrize("name", ["ask", "reply"])
def test_scope_change_after_accepted_post_stops_before_reading_results(name):
    async def scenario():
        tools, turn, call, client, checks = setup(name, deny_at=2)
        with pytest.raises(Refused):
            await tools.execute(turn, call)
        assert [name for name, args in client.calls] == [name]
        assert len(checks) == 2 and turn.question_ids == ["answer"]

    asyncio.run(scenario())


class RefusingClient(Client):
    def __init__(self, status):
        super().__init__()
        self.status = status

    async def call(self, name, **args):
        self.calls.append((name, args))
        raise McpCallError(self.status, "refused")


@pytest.mark.parametrize("status", [400, 403, 422])
def test_an_ask_refused_before_intake_names_no_result(status):
    # 2026-11-02: a turn listing an ask that stored no question held its whole request
    # (the browser waits for every declared result) and hid finished answers beside it.
    async def scenario():
        tools, turn, call, _client, _checks = setup("ask")
        tools.client = RefusingClient(status)
        result = await tools.execute(turn, call)
        assert result["tool_error"] and result["status_code"] == status
        assert call.question_id == "" and turn.question_ids == []

    asyncio.run(scenario())


def test_an_ask_whose_answer_may_exist_keeps_its_id():
    # A lost POST (5xx) may have stored the question under its pre-recorded ID.
    async def scenario():
        tools, turn, call, _client, _checks = setup("ask")
        tools.client = RefusingClient(503)
        result = await tools.execute(turn, call)
        assert result["tool_error"] and call.question_id == "answer"

    asyncio.run(scenario())


@pytest.mark.parametrize("unknown", [False, True])
def test_an_ask_rejected_before_dispatch_names_no_result(unknown):
    async def scenario():
        tools, turn, call, client, _checks = setup("ask")
        if unknown:
            tools._specs = {"other": tools._specs.pop("ask")}
        else:
            tools._specs["ask"]["toolSpec"]["inputSchema"]["json"] = {
                "type": "object",
                "properties": {"question": {"type": "string"}},
                "required": ["question"],
                "additionalProperties": False,
            }
            call.arguments["project_id"] = "another-project"
        result = await tools.execute(turn, call)
        assert result["tool_error"] and client.calls == []
        assert call.question_id == "" and turn.question_ids == []
        assert turn.result_ids() == []

    asyncio.run(scenario())
