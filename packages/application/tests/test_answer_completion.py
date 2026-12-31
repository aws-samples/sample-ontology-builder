import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from application.questions.agent_loop import REPAIR, REWRITE, AgentLoop, StopTurn
from application.questions.agent_models import AgentLimits, AgentTurn, ToolCall
from application.questions.agent_store import TurnChanged
from application.questions.agent_words import untrusted
from application.questions.question_store import AnsweredScope
from application.refusals import Refused
from core.query.firewall import EVERYTHING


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


def read(compacted=False):
    result = {"status": "completed", "text": "definition"}
    if compacted:
        result = {"status": "completed", "compacted_by_host": "compacted"}
    return {
        "role": "user",
        "content": [
            {"toolResult": {"toolUseId": "read", "content": [{"text": untrusted(result)}]}}
        ],
    }


@pytest.mark.parametrize(
    ("spent", "compacted", "asked"),
    [
        ({"model_calls": 5}, False, REPAIR),
        ({"model_calls": 5}, True, REPAIR),
        ({"model_calls": 6}, False, REWRITE),
        ({"model_calls": 6}, True, ""),
        ({"model_calls": 3, "wrap_up": True}, False, REWRITE),
        ({"model_calls": 3, "wrap_up": True}, True, ""),
        # One tool call left: the answer's own.
        ({"model_calls": 3, "limits": AgentLimits(tool_calls=1)}, False, REWRITE),
        ({"model_calls": 3, "limits": AgentLimits(tool_calls=1)}, True, ""),
        # No response is left to write it with.
        ({"model_calls": 8}, False, ""),
    ],
)
def test_an_answer_is_written_again_only_where_that_can_complete_it(spent, compacted, asked):
    """Told in one message to read what was missing and to read no more, a turn wrote its
    answer again twice, 24 s, and what was missing was missing still (2026-12-31)."""

    async def partial(_):
        return {
            "state": "partial",
            "requirements": [{"requested": "Explain the terms", "status": "missing"}],
        }

    async def nothing(*_):
        pass

    loop = object.__new__(AgentLoop)
    loop.review_coverage, loop.check, loop.checkpoint = partial, nothing, nothing
    turn = SimpleNamespace(
        **{
            "text": "291 devices",
            "clarification": None,
            "answer_coverage": {},
            "coverage_checks": 0,
            "messages": [read(compacted)],
            "calls": [],
            "limits": AgentLimits(),
            "response_language": "en",
            **spent,
        }
    )
    assert asyncio.run(loop._coverage_ready(turn, "compose")) is not bool(asked)
    if asked:
        (block,) = turn.messages[-1]["content"]
        assert block["toolResult"]["content"][0]["text"].startswith(asked + "\n")
        assert turn.text == "" and turn.composed_fallback["text"] == "291 devices"
    else:
        assert turn.messages == [read(compacted)]
        said = "Requested parts not yet verified: Explain the terms"
        assert turn.text == "291 devices\n\n" + said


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
    # The review named no part of the question, so there is nothing to say after the answer:
    # a heading alone read as if a list had been cut off.
    assert turn.text == "Partial answer"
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
        question="Explain the devices",
        question_ids=[],
        earlier_results={},
        limits=AgentLimits(),
        text="",
        clarification=None,
        answer_coverage={},
        coverage_checks=0,
        coverage_repair_attempted=False,
        published_sections=[],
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


@pytest.mark.parametrize("revoked", [False, "permission", "cancel", "changed"])
@pytest.mark.parametrize("stage", ["before_review", "after_review"])
@pytest.mark.parametrize("budget", [2, 3])
def test_completed_checkpoint_resumes_without_another_model_call_but_rechecks_authority(
    revoked, stage, budget
):
    class ProcessLost(BaseException):
        pass

    saved = []
    checks = []
    provider_calls = []

    async def check(turn):
        checks.append(turn.id)

    async def checkpoint(turn):
        saved.append(AgentTurn.model_validate_json(turn.model_dump_json()))
        if (stage == "after_review" and turn.completion_ready) or (
            stage == "before_review" and turn.answer_check_pending and not turn.completion_ready
        ):
            raise ProcessLost()

    async def complete(turn):
        if turn.model_calls >= turn.limits.model_calls:
            return {"state": "unverified", "requirements": []}
        turn.model_calls += 1
        # The production coverage callback saves this reservation before calling the provider.
        await loop.checkpoint(turn)
        provider_calls.append(turn.id)
        return {"state": "complete", "requirements": []}

    async def schemas():
        return []

    async def execute(turn, call):
        return {"status": "grounded_answer", "sections": [], "message": "Completed answer"}

    now = datetime.now(UTC)
    turn = AgentTurn(
        id="q",
        project_id="p",
        user="owner",
        request_id="request-00000001",
        conversation_id="c",
        question="question",
        model_id="fake",
        created_at=now,
        deadline=now + timedelta(minutes=5),
        scope=AnsweredScope.of(EVERYTHING),
        status="running",
        model_usd=0.1,
        model_calls=1,
        limits=AgentLimits(model_calls=budget),
        calls=[ToolCall(id="compose", name="compose_answer", arguments={})],
        messages=[
            {
                "role": "assistant",
                "content": [
                    {
                        "toolUse": {"toolUseId": "compose", "name": "compose_answer", "input": {}},
                    }
                ],
            }
        ],
    )
    loop = object.__new__(AgentLoop)
    loop.check, loop.checkpoint, loop.review_coverage = check, checkpoint, complete
    loop.tools = SimpleNamespace(execute=execute, schemas=schemas)
    with pytest.raises(ProcessLost):
        asyncio.run(loop._tools(turn))
    resumed = saved[-1]
    assert resumed.completion_ready == (stage == "after_review")
    assert resumed.answer_check_pending == (stage == "before_review")
    assert resumed.calls[0].result is None
    assert resumed.text == "Completed answer"
    assert resumed.model_calls == 2

    async def recheck(turn):
        checks.append(turn.id)
        if revoked == "permission":
            raise Refused(403, "permission changed")
        if revoked == "cancel":
            raise StopTurn()
        if revoked == "changed":
            raise TurnChanged()

    async def store(turn):
        saved.append(AgentTurn.model_validate_json(turn.model_dump_json()))

    async def unexpected(*args):
        pytest.fail("a completed checkpoint called the model again")

    loop.check, loop.checkpoint, loop.response = recheck, store, unexpected
    latest = resumed.model_copy(deep=True)
    latest.cancel_requested = True
    loop.service = SimpleNamespace(
        cancel_children=lambda *_: None,
        settle=lambda turn: turn,
        turns=SimpleNamespace(get=lambda *_: latest),
    )
    before = len(checks)
    asyncio.run(loop._run(resumed))
    assert len(checks) > before
    final = saved[-1]
    expected = (
        "cancelled" if revoked in {"cancel", "changed"} else ("failed" if revoked else "completed")
    )
    assert final.status == expected
    assert not final.text if revoked else final.text.startswith("Completed answer")
    assert final.model_usd == (None if stage == "before_review" else 0.1)
    continued_check = not revoked and stage == "before_review" and budget > 2
    assert resumed.model_calls == (3 if continued_check else 2)
    assert len(provider_calls) == (1 if stage == "after_review" or continued_check else 0)
    if not revoked and stage == "before_review" and budget == 2:
        assert resumed.answer_coverage["state"] == "unverified"
