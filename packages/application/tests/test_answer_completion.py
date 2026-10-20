import asyncio
import json
from types import SimpleNamespace

import pytest

from application.questions.agent_loop import AgentLoop
from application.questions.agent_models import AgentLimits, ToolCall


def test_missing_parts_receive_one_targeted_repair_and_a_completed_review_is_not_repeated():
    called = []

    async def review(turn):
        called.append(turn.text)
        return {
            "state": "partial" if len(called) == 1 else "complete",
            "requirements": [
                {
                    "requested": "Explain Failed for each service",
                    "kind": "explanation",
                    "status": "missing" if len(called) == 1 else "complete",
                }
            ],
        }

    async def nothing(*_):
        pass

    loop = object.__new__(AgentLoop)
    loop.review_coverage, loop.check, loop.checkpoint = review, nothing, nothing
    turn = SimpleNamespace(
        text="291 devices",
        clarification=None,
        answer_coverage={},
        coverage_checks=0,
        messages=[],
        response_language="en",
    )

    async def run():
        assert not await loop._coverage_ready(turn, "compose-1")
        assert turn.messages[-1]["content"][0]["toolResult"]["toolUseId"] == "compose-1"
        turn.text = "291 devices. Failed has these service-specific meanings."
        assert await loop._coverage_ready(turn, "compose-2")
        assert await loop._coverage_ready(turn, "compose-2")

    asyncio.run(run())
    assert len(called) == 2 and turn.answer_coverage["state"] == "complete"


def test_missing_evidence_is_not_completed_when_the_review_is_unavailable():
    async def unknown(_):
        return {"state": "unverified", "requirements": []}

    async def nothing(*_):
        pass

    loop = object.__new__(AgentLoop)
    loop.review_coverage, loop.check, loop.checkpoint = unknown, nothing, nothing
    turn = SimpleNamespace(
        text="Partial answer",
        clarification=None,
        answer_coverage={},
        coverage_checks=0,
        messages=[],
        response_language="en",
    )
    assert asyncio.run(loop._coverage_ready(turn))
    assert "not yet verified" in turn.text
    assert turn.answer_coverage["state"] == "unverified"


def test_identical_partial_answers_do_not_request_repair_again_after_resume():
    calls = []

    async def partial(turn):
        calls.append(turn.text)
        return {"state": "partial", "requirements": [{"requested": "Explain", "status": "missing"}]}

    async def nothing(*_):
        pass

    loop = object.__new__(AgentLoop)
    loop.review_coverage, loop.check, loop.checkpoint = partial, nothing, nothing
    turn = SimpleNamespace(
        text="291 devices",
        clarification=None,
        answer_coverage={},
        coverage_checks=0,
        coverage_repair_attempted=False,
        messages=[],
        response_language="en",
    )
    assert not asyncio.run(loop._coverage_ready(turn, "compose-1"))
    turn = SimpleNamespace(**json.loads(json.dumps(vars(turn))))
    for id in ("compose-2", "compose-3"):
        turn.text = "291 devices"
        assert asyncio.run(loop._coverage_ready(turn, id))
    assert len(calls) == 1 and turn.coverage_checks == 1
    assert len(turn.messages) == 1 and turn.coverage_repair_attempted


@pytest.mark.parametrize("compose_first", [False, True])
def test_repair_keeps_one_result_for_every_tool_in_the_batch(compose_first):
    async def nothing(*_):
        pass

    async def partial(turn):
        ids = {b["toolResult"]["toolUseId"] for b in turn.messages[-1]["content"]}
        assert ids == {"lookup", "compose"}
        return {"state": "partial", "requirements": [{"requested": "Explain", "status": "missing"}]}

    calls = [
        ToolCall(id="lookup", name="get_document", arguments={}),
        ToolCall(id="compose", name="compose_answer", arguments={}),
    ]
    if compose_first:
        calls.reverse()

    async def execute(turn, call):
        return (
            {"status": "grounded_answer", "sections": [], "message": "291 devices"}
            if call.id == "compose"
            else {"status": "read", "text": "original evidence"}
        )

    loop = object.__new__(AgentLoop)
    loop.review_coverage, loop.check, loop.checkpoint = partial, nothing, nothing
    loop.tools = SimpleNamespace(execute=execute)
    turn = SimpleNamespace(
        calls=calls,
        question_ids=[],
        limits=AgentLimits(),
        text="",
        clarification=None,
        answer_coverage={},
        coverage_checks=0,
        coverage_repair_attempted=False,
        response_language="en",
        advance=lambda *_: None,
        messages=[
            {
                "role": "assistant",
                "content": [
                    {"toolUse": {"toolUseId": c.id, "name": c.name, "input": {}}} for c in calls
                ],
            }
        ],
    )
    assert asyncio.run(loop._tools(turn))
    results = turn.messages[-1]["content"]
    assert [b["toolResult"]["toolUseId"] for b in results] == [c.id for c in calls]
    lookup = next(b["toolResult"] for b in results if b["toolResult"]["toolUseId"] == "lookup")
    assert "original evidence" in lookup["content"][0]["text"]
    assert all(call.result is None for call in calls)
