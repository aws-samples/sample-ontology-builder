import asyncio
from types import SimpleNamespace

from application.questions.agent_loop import AgentLoop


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
