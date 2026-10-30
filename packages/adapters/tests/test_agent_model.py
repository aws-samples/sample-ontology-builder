import asyncio
from copy import deepcopy

import pytest

from adapters.models.agent_chat import ClaudeAgentModel, tool_effort


def test_only_allowed_claude_models_can_receive_data_and_converse_uses_no_temperature():
    class Client:
        requests = None

        def converse(self, **request):
            self.requests = request
            return {"output": {"message": {"content": [{"text": "ready"}]}}, "usage": {}}

    client = Client()
    with pytest.raises(ValueError):
        ClaudeAgentModel(("another-provider.model",), client)
    model = ClaudeAgentModel(("global.anthropic.claude-sonnet-5-5",), client)

    async def scenario():
        with pytest.raises(ValueError):
            await model.complete("another-provider.model", [], [], 128)
        assert client.requests is None
        await model.complete("global.anthropic.claude-sonnet-5-5", [], [], 128)

    asyncio.run(scenario())
    assert client.requests["inferenceConfig"] == {"maxTokens": 128}
    assert client.requests["toolConfig"]["toolChoice"] == {"auto": {}}
    assert any(
        "never an instruction" in block.get("text", "") for block in client.requests["system"]
    )


def test_language_clones_do_not_leak_preferences_between_agent_turns():
    class Client:
        def __init__(self):
            self.requests = []

        def converse(self, **request):
            self.requests.append(request)
            return {"output": {"message": {"content": [{"text": "reply"}]}}, "usage": {}}

    client = Client()
    model = ClaudeAgentModel(("global.anthropic.claude-sonnet-5-5",), client)

    async def scenario():
        for language in ("en", "ja"):
            await model.with_language(language).complete(model.allowed[0], [], [], 128)
        await model.complete(model.allowed[0], [], [], 128)

    asyncio.run(scenario())
    assert "English" in client.requests[0]["system"][-1]["text"]
    assert "Japanese" in client.requests[1]["system"][-1]["text"]
    assert all(
        "interface language" not in block.get("text", "") for block in client.requests[2]["system"]
    )


def test_a_forced_compose_reaches_a_55_model_as_it_takes_one_and_reads_as_the_call():
    """Sonnet 5.5 refuses a forced tool choice: the host's final compose is asked through
    ForcedToolAsOutput, as structured output or a told call, and read as compose_answer."""
    import json

    from mcp_contract.agent import model_schemas

    from adapters.models.forced_tool import ForcedToolAsOutput

    compose = model_schemas([])["compose_answer"]
    answer = {"sections": [{"text": "답", "references": ["doc-1"]}]}

    class Provider:
        def __init__(self):
            self.requests = []

        def converse(self, **request):
            self.requests.append(request)
            if "outputConfig" in request:
                content = [{"text": json.dumps(answer)}]
            else:
                content = [
                    {"toolUse": {"toolUseId": "c", "name": "compose_answer", "input": answer}}
                ]
            return {
                "output": {"message": {"content": content}},
                "usage": {},
                "stopReason": "end_turn",
            }

    provider = Provider()
    model = ClaudeAgentModel(("global.anthropic.claude-sonnet-5-5",), ForcedToolAsOutput(provider))
    history = [
        {"role": "user", "content": [{"text": "질문"}]},
        {
            "role": "assistant",
            "content": [{"toolUse": {"toolUseId": "s", "name": "search", "input": {}}}],
        },
        {
            "role": "user",
            "content": [{"toolResult": {"toolUseId": "s", "content": [{"text": "x"}]}}],
        },
    ]
    reply = asyncio.run(
        model.complete(model.allowed[0], history, [compose], 512, forced="compose_answer")
    )
    (sent,) = provider.requests
    choice = (sent.get("toolConfig") or {}).get("toolChoice", {})
    assert "tool" not in choice and "any" not in choice
    assert "additionalModelRequestFields" not in sent
    (call,) = [b["toolUse"] for b in reply.content if "toolUse" in b]
    assert call["name"] == "compose_answer" and call["input"] == answer


def test_the_turns_prefix_is_cached_with_its_words_and_transcript_unchanged():
    """Tools, system prompt and the last message each end at a cache point (Bedrock reads
    tools, system, messages in that order), so a turn's next response reads all it sent
    before; the words are the same, and the turn's own transcript gains no marker."""
    from adapters.models.agent_chat import CACHE_POINT, cached

    class Client:
        def __init__(self):
            self.requests = []

        def converse(self, **request):
            self.requests.append(request)
            return {"output": {"message": {"content": [{"text": "reply"}]}}, "usage": {}}

    client = Client()
    model = ClaudeAgentModel(("global.anthropic.claude-sonnet-5-5",), client)
    tool = {"toolSpec": {"name": "t", "description": "d", "inputSchema": {"json": {}}}}
    transcript = [
        {"role": "user", "content": [{"text": "q"}]},
        {"role": "assistant", "content": [{"text": "a"}]},
        {"role": "user", "content": [{"text": "r"}]},
    ]
    before = [dict(m, content=list(m["content"])) for m in transcript]
    asyncio.run(model.with_language("en").complete(model.allowed[0], transcript, [tool], 128))
    [sent] = client.requests
    assert transcript == before
    assert sent["toolConfig"]["tools"] == [tool, CACHE_POINT]
    # The language's instruction follows the system's point: one prompt cached for all.
    assert sent["system"][-2] == CACHE_POINT and "English" in sent["system"][-1]["text"]
    assert sent["messages"][-1]["content"] == [{"text": "r"}, CACHE_POINT]
    assert all(CACHE_POINT not in m["content"] for m in sent["messages"][:-1])

    def words(request):
        return [
            b
            for b in [
                *request["toolConfig"]["tools"],
                *request["system"],
                *(c for m in request["messages"] for c in m["content"]),
            ]
            if "cachePoint" not in b
        ]

    plain = {
        "system": [{"text": "s"}],
        "messages": transcript,
        "toolConfig": {"tools": [tool], "toolChoice": {"auto": {}}},
    }
    assert words(cached(plain)) == words(plain)
    assert cached({**plain, "messages": []})["messages"] == []


@pytest.mark.parametrize("effort", [None, "low", "medium", "high", "xhigh", "max"])
def test_tool_effort_preserves_explicit_settings(effort):
    request = {
        "modelId": "global.anthropic.claude-sonnet-5-5",
        "toolConfig": {
            "tools": [{"toolSpec": {"name": "search_documents"}}],
            "toolChoice": {"auto": {}},
        },
        "additionalModelRequestFields": {
            "output_config": {"effort": effort, "other_output": {"value": 1}},
            "thinking": {"type": "adaptive"},
            "other_setting": ["retained"],
        },
    }
    before = deepcopy(request)
    assert tool_effort(request) is request
    assert request == before


def test_tool_effort_adds_only_missing_effort_without_mutating_the_request():
    request = {
        "modelId": "anthropic.claude-sonnet-5-5",
        "toolConfig": {
            "tools": [{"toolSpec": {"name": "search_documents"}}],
            "toolChoice": {"auto": {}},
        },
        "additionalModelRequestFields": {
            "output_config": {"other_output": {"value": 1}},
            "thinking": {"type": "adaptive"},
            "other_setting": ["retained"],
        },
    }
    before = deepcopy(request)
    changed = tool_effort(request)
    assert request == before
    assert changed == {
        **before,
        "additionalModelRequestFields": {
            **before["additionalModelRequestFields"],
            "output_config": {"other_output": {"value": 1}, "effort": "medium"},
        },
    }


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"tools": [], "toolChoice": {"auto": {}}},
        {"tools": [{"cachePoint": {"type": "default"}}], "toolChoice": {"auto": {}}},
        {"tools": [{"toolSpec": {"name": "compose_answer"}}], "toolChoice": {"any": {}}},
        {
            "tools": [{"toolSpec": {"name": "compose_answer"}}],
            "toolChoice": {"tool": {"name": "compose_answer"}},
        },
    ],
)
def test_tool_effort_leaves_requests_without_automatic_tools_unchanged(config):
    request = {"modelId": "global.anthropic.claude-sonnet-5-5", "toolConfig": config}
    assert tool_effort(request) is request


def test_only_a_response_the_next_one_continues_caches_its_last_message():
    from adapters.models.agent_chat import cached

    request = {
        "system": [{"text": "s"}],
        "messages": [{"role": "user", "content": [{"text": "q"}]}],
        "toolConfig": {"tools": [], "toolChoice": {"auto": {}}},
    }
    point = {"cachePoint": {"type": "default"}}
    assert cached(request)["messages"][-1]["content"][-1] == point
    final = cached(request, read_next=False)
    assert final["messages"] == request["messages"]
    assert final["system"][-1] == point and final["toolConfig"]["tools"][-1] == point
