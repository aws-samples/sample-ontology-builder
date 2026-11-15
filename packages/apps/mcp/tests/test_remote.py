import asyncio
import time

import httpx
from mcp.server.auth.provider import AccessToken
from mcp_contract.data import TEMPLATES

from knoria_mcp.remote import create_app

PROTOCOL = "2025-11-25"


def test_public_key_outage_is_503_without_a_login_challenge(api_app, auth_config):
    from knoria_mcp.oauth_public_keys import KeyUnavailable

    class Unavailable:
        async def verify_token(self, _):
            raise KeyUnavailable("KMS unavailable")

    async def scenario():
        app = create_app(api=api_app, config=auth_config, token_verifier=Unavailable())
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="https://knoria.example",
            ) as client,
        ):
            response = await client.post(
                "/api/mcp",
                headers={"Authorization": "Bearer valid"},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert response.status_code == 503
            assert response.headers["retry-after"] == "2"
            assert "www-authenticate" not in response.headers

    asyncio.run(scenario())


class Tokens:
    def __init__(self, config):
        self.config = config

    async def verify_token(self, raw):
        if raw not in {"alice", "bob", "charlie", "limited", "no-scope"}:
            return None
        return AccessToken(
            token=raw,
            client_id="app",
            subject=raw,
            scopes=[] if raw == "no-scope" else [self.config.scope],
            resource=self.config.resource_url,
            expires_at=int(time.time()) + 300,
            claims={
                "iss": self.config.issuer,
                "connection_id": "test-connection",
                "project_ids": None,
            },
        )


def test_remote_discovery_authentication_and_no_public_api_routes(api_app, auth_config):
    async def scenario():
        app = create_app(api=api_app, config=auth_config, token_verifier=Tokens(auth_config))
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="https://knoria.example",
            ) as client,
        ):
            request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            refused = await client.post("/api/mcp", json=request)
            assert refused.status_code == 401
            assert (
                "/.well-known/oauth-protected-resource/api/mcp"
                in refused.headers["www-authenticate"]
            )
            meta = await client.get("/.well-known/oauth-protected-resource/api/mcp")
            assert meta.status_code == 200
            assert meta.json()["resource"] == auth_config.resource_url
            assert meta.json()["authorization_servers"] == [auth_config.issuer]
            assert meta.json()["scopes_supported"] == [auth_config.scope]
            assert (
                await client.get("/projects", headers={"Authorization": "Bearer alice"})
            ).status_code == 404
            assert (
                await client.post(
                    "/api/mcp", json=request, headers={"Authorization": "Bearer wrong"}
                )
            ).status_code == 401
            assert (
                await client.post(
                    "/api/mcp", json=request, headers={"Authorization": "Bearer no-scope"}
                )
            ).status_code == 403

    asyncio.run(scenario())


def test_browser_origins_must_be_explicit_even_for_localhost_or_the_server_itself(
    api_app, auth_config
):
    from dataclasses import replace

    config = replace(auth_config, allowed_origins=("https://browser.example",))

    async def scenario():
        app = create_app(api=api_app, config=config, token_verifier=Tokens(config))
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="https://knoria.example"
            ) as client,
        ):
            for origin in (
                "http://localhost:8765",
                "https://knoria.example",
                "https://callback.example",
            ):
                denied = await client.options(
                    "/api/mcp",
                    headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
                )
                assert denied.status_code == 400
                assert "access-control-allow-origin" not in denied.headers
            allowed = await client.options(
                "/api/mcp",
                headers={
                    "Origin": "https://browser.example",
                    "Access-Control-Request-Method": "POST",
                },
            )
            assert allowed.status_code == 200
            assert allowed.headers["access-control-allow-origin"] == "https://browser.example"

    asyncio.run(scenario())


def test_internal_api_failure_does_not_expose_provider_diagnostics(
    api_app, auth_config, monkeypatch
):
    def broken(sub):
        raise RuntimeError("private-provider-marker")

    monkeypatch.setattr(api_app.state.projects, "list_for", broken)

    async def scenario():
        app = create_app(api=api_app, config=auth_config, token_verifier=Tokens(auth_config))
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="https://knoria.example",
                headers={
                    "Authorization": "Bearer alice",
                    "Accept": "application/json, text/event-stream",
                },
            ) as client,
        ):
            response = await client.post(
                "/api/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "list_projects", "arguments": {}},
                },
            )
            result = response.json()["result"]
            assert result["isError"]
            assert "500" in str(result) and "private-provider-marker" not in str(result)

    asyncio.run(scenario())


def test_remote_requests_use_independent_principals_and_never_forward_tokens(
    api_app, auth_config, monkeypatch
):
    from knoria_mcp import remote

    seen = []
    original = remote.private_api

    def observed(api, config):
        private = original(api, config)

        @private.middleware("http")
        async def headers(request, call_next):
            seen.append(dict(request.headers))
            return await call_next(request)

        return private

    monkeypatch.setattr(remote, "private_api", observed)

    async def scenario():
        app = create_app(api=api_app, config=auth_config, token_verifier=Tokens(auth_config))
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="https://knoria.example",
            ) as client,
        ):

            async def call(user, name, arguments, id):
                response = await client.post(
                    "/api/mcp",
                    headers={
                        "Authorization": f"Bearer {user}",
                        "Accept": "application/json, text/event-stream",
                        "MCP-Protocol-Version": PROTOCOL,
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": id,
                        "method": "tools/call",
                        "params": {"name": name, "arguments": arguments},
                    },
                )
                assert response.status_code == 200, response.text
                return response.json()["result"]

            alice, bob = await asyncio.gather(
                call("alice", "list_projects", {}, 1),
                call("bob", "list_projects", {}, 2),
            )
            assert [p["id"] for p in alice["structuredContent"]["projects"]] == ["alpha"]
            assert [p["id"] for p in bob["structuredContent"]["projects"]] == ["beta"]
            denied = await call(
                "bob", "search_documents", {"project_id": "alpha", "query": "refund"}, 3
            )
            assert denied["isError"]
            assert "alpha-policy" not in str(denied)
            limited = await call("limited", "list_documents", {"project_id": "alpha"}, 4)
            assert not limited["isError"]
            assert limited["structuredContent"]["documents"] == []
            assert "alpha-policy" not in str(limited)
            found = await call(
                "alice", "search_documents", {"project_id": "alpha", "query": "refund"}, 5
            )
            hit = found["structuredContent"]["matches"][0]
            evidence = await client.post(
                "/api/mcp",
                headers={
                    "Authorization": "Bearer alice",
                    "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": PROTOCOL,
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "resources/read",
                    "params": {"uri": hit["uri"]},
                },
            )
            assert evidence.status_code == 200 and "alpha source" in evidence.text

    asyncio.run(scenario())
    assert seen and all("authorization" not in headers for headers in seen)
    assert api_app.dependency_overrides == {}


def test_the_standard_mcp_client_initializes_lists_tools_and_reads_a_resource(api_app, auth_config):
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async def scenario():
        app = create_app(api=api_app, config=auth_config, token_verifier=Tokens(auth_config))
        async with (
            app.router.lifespan_context(app),
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app),
                headers={"Authorization": "Bearer alice"},
            ) as http,
            streamable_http_client(auth_config.resource_url, http_client=http) as (read, write),
            ClientSession(read, write) as client,
        ):
            initialized = await client.initialize()
            assert initialized.server_info.name == "knoria"
            tools = await client.list_tools()
            names = {tool.name for tool in tools.tools}
            assert {"search_documents", "get_document_evidence", "get_question", "ask"} <= names
            # External agents answer from the model-sized tools; the data are resources.
            assert "read_project_data" not in names
            templates = await client.list_resource_templates()
            assert set(TEMPLATES.values()) <= {t.uri_template for t in templates.resource_templates}
            found = await client.call_tool(
                "search_documents", {"project_id": "alpha", "query": "refund"}
            )
            hit = found.structured_content["matches"][0]
            source = await client.read_resource(hit["uri"])
            assert "seven days" in source.contents[0].text

    asyncio.run(scenario())


def test_permission_narrowing_hides_a_previously_read_answer_in_tools_and_resources(
    api_app, auth_config
):
    from datetime import UTC, datetime

    from application.projects.access import Role
    from application.questions.question_store import Question
    from core.query.answer import Answer
    from core.query.firewall import DataScope

    api_app.state.projects.add_member("alpha", "charlie", Role.EDITOR)
    api_app.state.questions.put(
        Question(
            id="q-scope",
            project_id="alpha",
            question="Amount?",
            asked_by="charlie",
            asked_at=datetime.now(UTC),
            status="answered",
            answer=Answer(
                question="Amount?",
                status="answered",
                knowledge_version=1,
                sql="SELECT amount FROM shop.sales",
                columns=["amount"],
                rows=[["private-marker-123"]],
                message="private-marker-123",
            ),
        )
    )

    async def scenario():
        app = create_app(api=api_app, config=auth_config, token_verifier=Tokens(auth_config))
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="https://knoria.example",
                headers={
                    "Authorization": "Bearer charlie",
                    "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": PROTOCOL,
                },
            ) as client,
        ):
            body = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "get_question",
                    "arguments": {"project_id": "alpha", "question_id": "q-scope"},
                },
            }
            before = await client.post("/api/mcp", json=body)
            assert "private-marker-123" in before.text
            uri = before.json()["result"]["structuredContent"]["uri"]
            api_app.state.projects.set_scope(
                "alpha",
                "charlie",
                DataScope(
                    tables=frozenset({"shop.sales"}),
                    denied_columns=frozenset({"shop.sales.amount"}),
                ),
            )
            after = await client.post("/api/mcp", json=body | {"id": 2})
            assert after.json()["result"]["structuredContent"]["withheld"] == "access.narrowed"
            assert "private-marker-123" not in after.text and "SELECT amount" not in after.text
            resource = await client.post(
                "/api/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "resources/read",
                    "params": {"uri": uri},
                },
            )
            assert "access.narrowed" in resource.text and "private-marker-123" not in resource.text

    asyncio.run(scenario())


def test_get_on_the_endpoint_is_405_at_once_and_unauthenticated_get_still_challenges(
    api_app, auth_config
):
    """Lambda cannot stream: an SSE stream held open on GET ran to the function timeout."""

    async def scenario():
        app = create_app(api=api_app, config=auth_config, token_verifier=Tokens(auth_config))
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="https://knoria.example"
            ) as client,
        ):
            stream = await asyncio.wait_for(
                client.get(
                    "/api/mcp",
                    headers={"Authorization": "Bearer alice", "Accept": "text/event-stream"},
                ),
                timeout=5,
            )
            assert stream.status_code == 405 and stream.headers["allow"] == "POST"
            anonymous = await client.get("/api/mcp", headers={"Accept": "text/event-stream"})
            assert anonymous.status_code == 401
            assert "resource_metadata" in anonymous.headers["www-authenticate"]

    asyncio.run(scenario())
