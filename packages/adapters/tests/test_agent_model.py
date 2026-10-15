import asyncio

import pytest

from adapters.models.agent_chat import ClaudeAgentModel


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
