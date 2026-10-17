"""Run the actual stdio process against a loopback-only API and the standard MCP client."""

import asyncio
import socket
import sys

import uvicorn
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def test_stdio_cli_speaks_mcp_and_reads_the_same_scoped_document(api_app):
    async def scenario():
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(api_app, access_log=False, log_level="error", lifespan="off")
        )
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(20):
                while not server.started:
                    if task.done():
                        await task
                    await asyncio.sleep(0.01)
            # A new Python process imports the whole MCP package before it answers: on a
            # loaded CI runner that alone passed 20 s twice (2026-10-17). The session gets its
            # own, longer bound; a hang still fails.
            async with asyncio.timeout(120):
                parameters = StdioServerParameters(
                    command=sys.executable,
                    args=["-m", "knoria_mcp.cli", "--wait-seconds", "0"],
                    env={
                        "KNORIA_API_URL": f"http://127.0.0.1:{port}",
                        "KNORIA_TOKEN": "alice",
                    },
                )
                async with (
                    stdio_client(parameters) as (read, write),
                    ClientSession(read, write) as client,
                ):
                    initialized = await client.initialize()
                    assert initialized.server_info.name == "knoria"
                    # No tool loads whole datasets into a model; the data are resources.
                    tools = {tool.name for tool in (await client.list_tools()).tools}
                    assert "get_question" in tools and "read_project_data" not in tools
                    templates = await client.list_resource_templates()
                    assert any(
                        t.uri_template.startswith("knoria://projects/{project_id}/questions/")
                        for t in templates.resource_templates
                    )
                    projects = await client.call_tool("list_projects", {})
                    assert [p["id"] for p in projects.structured_content["projects"]] == ["alpha"]
                    result = await client.call_tool(
                        "search_documents", {"project_id": "alpha", "query": "refund"}
                    )
                    assert not result.is_error
                    hit = result.structured_content["matches"][0]
                    source = await client.read_resource(hit["uri"])
                    assert "seven days" in source.contents[0].text
                    denied = await client.call_tool("list_documents", {"project_id": "beta"})
                    assert denied.is_error and "beta-policy" not in str(denied)
        finally:
            server.should_exit = True
            await task
            listener.close()

    asyncio.run(scenario())
