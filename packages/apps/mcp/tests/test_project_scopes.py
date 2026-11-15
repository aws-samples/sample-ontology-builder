import asyncio
import base64
import hashlib
import time
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from application.mcp_oauth.connections import AuditContext, Scope
from application.mcp_oauth.state import Change, Key
from application.mcp_oauth.tokens import Tokens
from application.projects.access import Role
from knoria_mcp.oauth_verifier import KnoriaTokenVerifier
from knoria_mcp.remote import create_app


@pytest.mark.parametrize("allowed", [["alpha"], ["alpha", "beta"], None])
def test_projects_tools_and_resources_obey_the_connection_scope_and_revocation(
    api_app, auth_config, allowed
):
    api_app.state.projects.add_member("beta", "alice", Role.VIEWER)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    class Signer:
        def sign(self, claims):
            return jwt.encode(
                claims, key, algorithm="RS256", headers={"kid": "test", "typ": "at+jwt"}
            )

    def now():
        return int(time.time())

    tokens = Tokens(
        api_app.state.mcp_connections.store,
        Signer(),
        now,
        auth_config.issuer,
        auth_config.resource_url,
    )
    context = AuditContext(actor_type="user", actor_id="alice", request_id="scope-test")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(b"v" * 43).digest()).decode().rstrip("=")
    raw = tokens.approve(
        "alice",
        "app",
        "http://127.0.0.1/callback",
        challenge,
        Scope(mode="selected", project_ids=tuple(allowed)) if allowed else Scope(mode="all"),
        context,
        consent_changes=[Change(Key("CONSENT#scope"), None, {"used": True})],
    )
    issued = tokens.exchange_code(raw, "app", auth_config.resource_url, context)
    verifier = KnoriaTokenVerifier(
        auth_config.issuer,
        auth_config.resource_url,
        {"test"},
        tokens.connections,
        keys=SimpleNamespace(
            get_signing_key_from_jwt=lambda _: SimpleNamespace(key=key.public_key())
        ),
        now=now,
    )

    async def scenario():
        app = create_app(api=api_app, config=auth_config, token_verifier=verifier)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="https://knoria.example",
                headers={
                    "Authorization": f"Bearer {issued.access_token}",
                    "Accept": "application/json, text/event-stream",
                },
            ) as client,
        ):

            async def call(name, arguments):
                result = await client.post(
                    "/api/mcp",
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": name, "arguments": arguments},
                    },
                )
                assert result.status_code == 200, result.text
                return result.json()["result"]

            listed = await call("list_projects", {})
            assert sorted(p["id"] for p in listed["structuredContent"]["projects"]) == (
                allowed or ["alpha", "beta"]
            )
            for project in ["alpha", "beta"]:
                result = await call("list_documents", {"project_id": project})
                if allowed is None or project in allowed:
                    assert not result["isError"]
                else:
                    assert result["isError"] and "403" in str(result)
                    assert "beta-policy" not in str(result)
                    denied = await call(
                        "ask", {"project_id": project, "question": "count invoices"}
                    )
                    assert denied["isError"] and "403" in str(denied)
                    resource = await client.post(
                        "/api/mcp",
                        json={
                            "jsonrpc": "2.0",
                            "id": 2,
                            "method": "resources/read",
                            "params": {"uri": f"knoria://projects/{project}/documents"},
                        },
                    )
                    assert "error" in resource.json()
                    assert "beta-policy" not in resource.text
            connection = jwt.decode(issued.access_token, options={"verify_signature": False})[
                "connection_id"
            ]
            assert not tokens.connections.revoke("bob", connection, context)
            assert tokens.connections.revoke("alice", connection, context)
            denied = await client.post(
                "/api/mcp", json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"}
            )
            assert denied.status_code == 401

    asyncio.run(scenario())
