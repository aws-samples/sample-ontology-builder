"""The documented client completes MCP discovery, PKCE and a real signed-token exchange."""

import asyncio
import json
import runpy
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import httpx2
from mcp import ClientSession
from mcp.client.auth import AuthorizationCodeResult
from mcp.client.streamable_http import streamable_http_client

from knoria_mcp.connect import quick_config
from knoria_mcp.remote import create_app

from .test_oauth_http import csrf, start_nonce
from .test_oauth_http import setup as setup

EXAMPLE = runpy.run_path(str(Path(__file__).parents[1] / "examples/connect.py"))


def test_documented_client_signs_in_with_pkce_and_uses_a_resource_bound_token(
    api_app, auth_config, setup
):
    browser, authority, _ = setup
    authority.logins.projects = api_app.state.projects
    api_app.state.mcp_connections = authority.tokens.connections
    authorizations = []

    class Login:
        redirect_uri = "http://127.0.0.1:8765/callback"
        result = None

        async def redirect(self, url):
            response = browser.get(url)
            assert response.status_code == 302, response.text
            flow = parse_qs(urlsplit(response.headers["location"]).query)["flow"][0]
            page = browser.get(response.headers["location"])
            before = browser.post(
                "/oauth/mcp/consent",
                headers={"Origin": auth_config.issuer},
                data={
                    "flow": flow,
                    "csrf": csrf(page),
                    "start_nonce": start_nonce(page),
                    "action": "login",
                },
            )
            state = parse_qs(urlsplit(before.headers["location"]).query)["state"][0]
            callback = browser.get(
                "/oauth/mcp/callback", params={"code": "upstream-code", "state": state}
            )
            page = browser.get(callback.headers["location"])
            allowed = browser.post(
                "/oauth/mcp/consent",
                headers={"Origin": auth_config.issuer},
                data={
                    "flow": flow,
                    "csrf": csrf(page),
                    "action": "approve",
                    "mode": "current",
                    "current_project": "alpha",
                },
            )
            assert allowed.status_code == 303, allowed.text
            reply = parse_qs(urlsplit(allowed.headers["location"]).query)
            self.result = AuthorizationCodeResult(
                code=reply["code"][0], state=reply["state"][0], iss=reply["iss"][0]
            )
            authorizations.append(url)

        async def receive(self):
            return self.result

    async def scenario():
        app = create_app(api=api_app, config=auth_config, token_verifier=authority.verifier)
        api_transport = httpx2.ASGITransport(app=app)
        auth_transport = httpx2.ASGITransport(app=browser.app)

        async def route(request):
            assert request.url.host == "knoria.example"
            if request.url.path == "/api/mcp" or "oauth-protected-resource" in request.url.path:
                return await api_transport.handle_async_request(request)
            return await auth_transport.handle_async_request(request)

        auth = EXAMPLE["provider"](auth_config.resource_url, "", "", auth_config.scope, Login())
        async with (
            app.router.lifespan_context(app),
            httpx2.AsyncClient(
                auth=auth, transport=httpx2.MockTransport(route), follow_redirects=False
            ) as http,
            streamable_http_client(auth_config.resource_url, http_client=http) as (read, write),
            ClientSession(read, write) as client,
        ):
            await client.initialize()
            result = await client.call_tool("list_projects", {})
            assert not result.is_error
            assert [p["id"] for p in result.structured_content["projects"]] == ["alpha"]
            assert len(authorizations) == 1
            tokens = await auth.context.storage.get_tokens()
            copied = json.loads(quick_config(auth_config.resource_url, tokens))["mcpServers"][
                "Knoria"
            ]
            assert tokens.refresh_token not in json.dumps(copied)
            async with httpx2.AsyncClient(
                transport=httpx2.MockTransport(route), headers=copied["headers"]
            ) as quick:
                response = await quick.post(
                    auth_config.resource_url,
                    headers={"Accept": "application/json, text/event-stream"},
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                )
                assert response.status_code == 200

    asyncio.run(scenario())


def test_browser_callback_rejects_unrelated_logins_and_does_not_echo_codes():
    async def scenario():
        login = EXAMPLE["BrowserLogin"](8765)
        login.state = "expected"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=login.app), base_url="http://localhost:8765"
        ) as client:
            wrong = await client.get("/callback?code=private-code&state=wrong")
            assert wrong.status_code == 400
            assert not login.result.done()
            okay = await client.get("/callback?code=private-code&state=expected")
            assert okay.status_code == 200
            assert "private-code" not in okay.text and "expected" not in okay.text
            assert okay.headers["cache-control"] == "no-store"
            assert (await login.receive()).code == "private-code"
            assert (await client.get("/callback?code=again&state=expected")).status_code == 400

    asyncio.run(scenario())
