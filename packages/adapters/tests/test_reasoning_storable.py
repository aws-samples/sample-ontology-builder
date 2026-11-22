"""A response's redacted reasoning is kept in the turn as JSON (adapters.models.reasoning
.storable): Converse gives it as bytes, and a turn holding bytes could not be written."""

import base64
from datetime import UTC, datetime

from adapters.models.agent_streaming import ResponseBlocks
from adapters.models.reasoning import storable, without_reasoning
from application.questions.agent_models import AgentTurn
from application.questions.question_store import AnsweredScope
from core.query.firewall import EVERYTHING

RAW = b"\x8a\xff\x00redacted"


def turn() -> AgentTurn:
    now = datetime.now(UTC)
    return AgentTurn(
        id="t", project_id="p", user="u", request_id="r" * 16, conversation_id="c",
        question="q", model_id="m", created_at=now, deadline=now,
        scope=AnsweredScope.of(EVERYTHING),
    )  # fmt: skip


def test_a_streamed_redacted_block_is_kept_as_text_and_the_turn_is_written():
    blocks = ResponseBlocks()
    blocks.take(
        {
            "contentBlockDelta": {
                "contentBlockIndex": 0,
                "delta": {"reasoningContent": {"redactedContent": RAW}},
            }
        }
    )
    blocks.take({"contentBlockDelta": {"contentBlockIndex": 1, "delta": {"text": "hi"}}})
    blocks.take({"messageStop": {"stopReason": "end_turn"}})
    reply = blocks.reply("m")
    [private, said] = reply.content
    assert base64.b64decode(private["reasoningContent"]["redactedContent"]) == RAW
    held = turn()
    held.messages.append({"role": "assistant", "content": reply.content})
    assert AgentTurn.model_validate_json(held.model_dump_json()).messages[0]["content"][1] == said
    # Never replayed: what the model is sent again has no reasoning at all.
    assert without_reasoning(held.messages)[0]["content"] == [said]


def test_a_response_without_redacted_reasoning_is_kept_as_it_is():
    content = [{"reasoningContent": {"reasoningText": {"text": "t", "signature": "s"}}}]
    assert storable(content) == content
