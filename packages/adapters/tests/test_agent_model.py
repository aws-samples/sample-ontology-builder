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
