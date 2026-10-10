import asyncio

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from adapters.execution.mcp.api import KnoriaApi, segment


@pytest.mark.parametrize(
    "value", ["", "..", ".", "p/../other", "p%2Fother", "p\\other", "p?x", "p#fragment", "\r\n"]
)
def test_tool_ids_cannot_change_an_api_route(value):
    with pytest.raises(ToolError):
        segment(value)


def test_mcp_cannot_use_unexposed_api_routes_and_does_not_retry_writes():
    called = []

    def respond(request):
        called.append(request)
        return httpx.Response(503, json={"detail": "secret provider diagnostic"})

    async def scenario():
        async with httpx.AsyncClient(
            base_url="http://test", transport=httpx.MockTransport(respond)
        ) as client:
            api = KnoriaApi(client)
            with pytest.raises(Exception, match="not available"):
                await api.post("/projects/p/knowledge/changes", {"apply": True})
            with pytest.raises(Exception, match="not available"):
                await api.get("//elsewhere.example/projects")
            assert called == []
            with pytest.raises(Exception) as error:
                await api.post("/projects/p/questions", {"question": "Count?"})
            assert "secret provider diagnostic" not in str(error.value)
            assert len(called) == 1

    asyncio.run(scenario())
