"""Request transformations never replay signatures bound to the old conversation."""

import asyncio
import copy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from adapters.models.agent_chat import CACHE_POINT, ClaudeAgentModel, cached
from adapters.models.agent_streaming import StreamingClaudeAgentModel
from adapters.models.reasoning import without_reasoning
from application.questions.agent_context import compact
from application.questions.agent_loop import AgentLoop
from application.questions.agent_models import AgentTurn
from application.questions.agent_words import untrusted
from application.questions.question_store import AnsweredScope
from packages.adapters.tests.test_agent_streaming import ComposeClient, compose_tool, delta

MODEL = "global.anthropic.claude-sonnet-5-5"


def schema(name):
    return {
        "toolSpec": {"name": name, "inputSchema": {"json": {"type": "object", "properties": {}}}}
    }


def history():
    return [
        {"role": "user", "content": [{"text": "Read the policy."}]},
        {
            "role": "assistant",
            "content": [
                {"reasoningContent": {"reasoningText": {"text": "private", "signature": "signed"}}},
                {"reasoningContent": {"redactedContent": b"opaque"}},
                {"toolUse": {"toolUseId": "read", "name": "read", "input": {}}},
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "toolResult": {
                        "toolUseId": "read",
                        "content": [
                            {
                                "text": untrusted(
                                    {"message": "The policy.", "text": "detail " * 1000}
                                )
                            }
                        ],
                    }
                }
            ],
        },
    ]


def no_signatures(messages):
    assert all("reasoningContent" not in block for m in messages for block in m["content"])


def test_reasoning_only_messages_are_removed_and_adjacent_content_keeps_its_order():
    messages = [
        {"role": "user", "content": [{"text": "first"}]},
        {"role": "assistant", "content": [history()[1]["content"][0], CACHE_POINT]},
        {"role": "user", "content": [{"text": "second"}]},
    ]
    before = copy.deepcopy(messages)
    assert without_reasoning(messages) == [
        {"role": "user", "content": [{"text": "first"}, {"text": "second"}]}
    ]
    assert messages == before
    assert without_reasoning([messages[1]]) == []


def test_cache_boundaries_use_clean_messages_and_do_not_mutate_the_transcript():
    messages = history()
    before = copy.deepcopy(messages)
    request = {
        "modelId": MODEL,
        "system": [{"text": "System"}],
        "messages": messages,
        "toolConfig": {"tools": [schema("read")], "toolChoice": {"auto": {}}},
    }
    research = cached(request)
    no_signatures(research["messages"])
    assert research["messages"][-1]["content"][-1] == CACHE_POINT
    assert research["system"][-1] == research["toolConfig"]["tools"][-1] == CACHE_POINT
    assert cached(request) == research
    final = cached(request, read_next=False)
    assert all("cachePoint" not in b for m in final["messages"] for b in m["content"])
    assert messages == before
    assert research["messages"][1]["content"] == [before[1]["content"][2]]
    assert research["messages"][2]["content"][:-1] == before[2]["content"]


def test_loop_tool_switch_sends_clean_history_on_both_sides_of_document_read():
    class Client:
        def __init__(self):
            self.requests = []

        def converse_stream(self, **request):
            self.requests.append(request)

            def events():
                yield {"messageStop": {"stopReason": "end_turn"}}

            return {"stream": events()}

    now = datetime.now(UTC)
    messages = history()
    before = copy.deepcopy(messages)
    turn = AgentTurn(
        id="turn",
        project_id="p",
        user="reader",
        request_id="request-00000001",
        conversation_id="conversation",
        question="Read the policy.",
        model_id=MODEL,
        created_at=now,
        deadline=now + timedelta(minutes=5),
        scope=AnsweredScope(),
        messages=messages,
    )
    client = Client()
    loop = AgentLoop(
        SimpleNamespace(save=lambda *a, **k: None),
        StreamingClaudeAgentModel((MODEL,), client, engine=None),
        SimpleNamespace(),
    )

    async def run():
        tools = [schema(n) for n in ("read", "begin_answer", "compose_answer")]
        await loop.response(turn, tools)
        turn.source_revisions = {"policy": {"analysis_version": 1}}
        await loop.response(turn, tools)

    asyncio.run(run())
    assert [
        [t["toolSpec"]["name"] for t in r["toolConfig"]["tools"] if "toolSpec" in t]
        for r in client.requests
    ] == [["read", "compose_answer"], ["read", "begin_answer"]]
    for request in client.requests:
        no_signatures(request["messages"])
    assert turn.messages == before


@pytest.mark.parametrize("streamed", [False, True])
def test_ordinary_requests_strip_signatures_after_real_context_compaction(streamed):
    messages = history()
    messages += [
        {
            "role": "assistant",
            "content": [copy.deepcopy(messages[1]["content"][0]), {"text": "Read."}],
        },
        {"role": "user", "content": [{"text": "Continue."}]},
    ]
    assert compact(messages, 1, keep_last=True) > 0
    before = copy.deepcopy(messages)

    class Client:
        def converse(self, **request):
            self.request = request
            return {"output": {"message": {"content": [{"text": "Done."}]}}, "usage": {}}

        def converse_stream(self, **request):
            self.request = request
            return {"stream": iter_stream()}

    def iter_stream():
        yield delta(0, text="Done.")
        yield {"messageStop": {"stopReason": "end_turn"}}

    async def ignore(_):
        pass

    client = Client()
    if streamed:
        asyncio.run(
            StreamingClaudeAgentModel((MODEL,), client).stream(MODEL, messages, [], 4096, ignore)
        )
    else:
        asyncio.run(ClaudeAgentModel((MODEL,), client).complete(MODEL, messages, [], 4096))
    no_signatures(client.request["messages"])
    assert messages == before
    assert (
        "compacted_by_host"
        in client.request["messages"][2]["content"][0]["toolResult"]["content"][0]["text"]
    )


def test_structured_composition_drops_private_signatures_before_rewriting_tool_history():
    messages = history()
    before = copy.deepcopy(messages)
    client = ComposeClient(
        [
            delta(0, text='{"sections":[{"text":"The policy.","references":["policy"]}]}'),
            {"contentBlockStop": {"contentBlockIndex": 0}},
            {"messageStop": {"stopReason": "end_turn"}},
        ]
    )

    async def ignore(_):
        pass

    asyncio.run(
        StreamingClaudeAgentModel((MODEL,), client).stream_compose(
            MODEL, messages, [compose_tool()], 4096, ignore
        )
    )
    [request] = client.requests
    assert "outputConfig" in request and "toolConfig" not in request
    no_signatures(request["messages"])
    assert all(
        "toolUse" not in b and "toolResult" not in b
        for m in request["messages"]
        for b in m["content"]
    )
    assert messages == before
