import asyncio
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from application.mcp_connections import McpConnectionGrant
from application.projects.access import Role
from knoria_mcp.auth import CognitoTokenVerifier
from knoria_mcp.remote import create_app


@pytest.mark.parametrize("allowed", [["alpha"], ["alpha", "beta"], None])
def test_project_scope_filters_lists_and_refuses_other_projects_even_for_a_member(
    api_app, auth_config, allowed
):
    api_app.state.projects.add_member("beta", "alice", Role.VIEWER)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    client_id = auth_config.client_id if allowed is None else "scoped-client"
    if allowed is not None:
        api_app.state.mcp_grants.put_if_absent(
            McpConnectionGrant(
                client_id=client_id,
                owner="alice",
                project_ids=allowed,
                created_at=datetime.now(UTC),
            )
        )
    check = CognitoTokenVerifier(
        auth_config,
        keys=SimpleNamespace(
            get_signing_key_from_jwt=lambda _: SimpleNamespace(key=key.public_key())
        ),
        grants=api_app.state.mcp_grants,
    )
    token = jwt.encode(
        {
            "iss": auth_config.issuer,
            "aud": auth_config.resource_url,
            "sub": "alice",
            "client_id": client_id,
            "token_use": "access",
            "scope": auth_config.scope,
            "exp": int(time.time()) + 300,
        },
        key,
        algorithm="RS256",
    )

    async def scenario():
        app = create_app(api=api_app, config=auth_config, token_verifier=check)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="https://knoria.example",
                headers={
                    "Authorization": f"Bearer {token}",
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
                assert result.status_code == 200
                return result.json()["result"]

            listed = await call("list_projects", {})
            assert not listed["isError"]
            ids = [p["id"] for p in listed["structuredContent"]["projects"]]
            assert sorted(ids) == (allowed or ["alpha", "beta"])
            for project in ["alpha", "beta"]:
                result = await call("list_documents", {"project_id": project})
                if allowed is None or project in allowed:
                    assert not result["isError"]
                else:
                    assert result["isError"]
                    assert "403" in str(result)
                    assert "beta-policy" not in str(result)
                    refused_write = await call(
                        "ask", {"project_id": project, "question": "count invoices"}
                    )
                    assert refused_write["isError"]
                    assert "403" in str(refused_write)
                    resource = await client.post(
                        "/api/mcp",
                        json={
                            "jsonrpc": "2.0",
                            "id": 2,
                            "method": "resources/read",
                            "params": {"uri": f"knoria://projects/{project}/documents/policy"},
                        },
                    )
                    assert "error" in resource.json()
                    assert "beta-policy" not in resource.text

    asyncio.run(scenario())


def test_scoped_client_rejects_another_user_and_unknown_clients(api_app, auth_config):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    api_app.state.mcp_grants.put_if_absent(
        McpConnectionGrant(
            client_id="scoped",
            owner="alice",
            project_ids=["alpha"],
            created_at=datetime.now(UTC),
        )
    )
    check = CognitoTokenVerifier(
        auth_config,
        keys=SimpleNamespace(
            get_signing_key_from_jwt=lambda _: SimpleNamespace(key=key.public_key()),
        ),
        grants=api_app.state.mcp_grants,
    )
    for user, client_id in [("bob", "scoped"), ("alice", "unknown")]:
        encoded = jwt.encode(
            {
                "iss": auth_config.issuer,
                "aud": auth_config.resource_url,
                "sub": user,
                "client_id": client_id,
                "token_use": "access",
                "scope": auth_config.scope,
                "exp": int(time.time()) + 300,
            },
            key,
            algorithm="RS256",
        )
        assert asyncio.run(check.verify_token(encoded)) is None


def test_a_revoked_connection_refuses_its_unexpired_token_at_once(api_app, auth_config):
    from application.mcp_connections import revoke_connection, scoped_client

    class Issuer:
        def __init__(self):
            self.deleted = []

        def create(self, name):
            return "revocable"

        def delete(self, client_id):
            self.deleted.append(client_id)

    issuer = Issuer()
    grant = scoped_client(api_app.state.mcp_grants, issuer, "alice", ["alpha"])
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    check = CognitoTokenVerifier(
        auth_config,
        keys=SimpleNamespace(
            get_signing_key_from_jwt=lambda _: SimpleNamespace(key=key.public_key()),
        ),
        grants=api_app.state.mcp_grants,
    )
    token = jwt.encode(
        {
            "iss": auth_config.issuer,
            "aud": auth_config.resource_url,
            "sub": "alice",
            "client_id": grant.client_id,
            "token_use": "access",
            "scope": auth_config.scope,
            "exp": int(time.time()) + 900,
        },
        key,
        algorithm="RS256",
    )
    accepted = asyncio.run(check.verify_token(token))
    assert accepted is not None and accepted.claims["project_ids"] == ["alpha"]
    assert not revoke_connection(api_app.state.mcp_grants, issuer, "bob", grant.client_id)
    assert asyncio.run(check.verify_token(token)) is not None
    assert revoke_connection(api_app.state.mcp_grants, issuer, "alice", grant.client_id)
    assert issuer.deleted == [grant.client_id]
    # The same token, still within its lifetime: refused by the very next request.
    assert asyncio.run(check.verify_token(token)) is None
