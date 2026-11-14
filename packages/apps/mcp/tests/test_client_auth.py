"""The documented client completes MCP discovery, PKCE and a real signed-token exchange."""

import asyncio
import base64
import hashlib
import json
import runpy
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import httpx2
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import ClientSession
from mcp.client.auth import AuthorizationCodeResult
from mcp.client.streamable_http import streamable_http_client

from knoria_mcp.auth import CognitoTokenVerifier
from knoria_mcp.connect import quick_config
from knoria_mcp.remote import create_app

EXAMPLE = runpy.run_path(str(Path(__file__).parents[1] / "examples/connect.py"))


def test_documented_client_signs_in_with_pkce_and_uses_a_resource_bound_token(api_app, auth_config):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    verifier = CognitoTokenVerifier(
        auth_config,
        keys=SimpleNamespace(
            get_signing_key_from_jwt=lambda _: SimpleNamespace(key=key.public_key())
        ),
    )
    authorizations = []
    exchanges = []

    class Login:
        redirect_uri = "http://localhost:8765/callback"

        async def redirect(self, url):
            assert urlsplit(url).hostname == "issuer.example"
            request = parse_qs(urlsplit(url).query)
            assert request["client_id"] == [auth_config.client_id]
            assert request["resource"] == [auth_config.resource_url]
            assert request["code_challenge_method"] == ["S256"]
            assert request["redirect_uri"] == [self.redirect_uri]
            assert auth_config.scope in request["scope"][0].split()
            authorizations.append(request)

        async def receive(self):
            return AuthorizationCodeResult(
                code="synthetic-code",
                state=authorizations[-1]["state"][0],
                iss=auth_config.issuer,
            )

    async def scenario():
        app = create_app(api=api_app, config=auth_config, token_verifier=verifier)
        api_transport = httpx2.ASGITransport(app=app)

        async def route(request):
            if request.url.host == "knoria.example":
                return await api_transport.handle_async_request(request)
            assert request.url.host == "issuer.example"
            assert "authorization" not in request.headers
            if "/.well-known/" in request.url.path:
                return httpx2.Response(
                    200,
                    json={
                        "issuer": auth_config.issuer,
                        "authorization_endpoint": "https://issuer.example/oauth2/authorize",
                        "token_endpoint": "https://issuer.example/oauth2/token",
                        "response_types_supported": ["code"],
                        # Cognito's OIDC document omits the PKCE/grant fields even though
                        # its documented code flow supports S256 and public clients.
                        "token_endpoint_auth_methods_supported": [
                            "client_secret_basic",
                            "client_secret_post",
                        ],
                    },
                )
            assert request.url.path == "/oauth2/token"
            form = parse_qs(request.content.decode())
            assert form["code"] == ["synthetic-code"]
            assert form["resource"] == [auth_config.resource_url]
            assert form["client_id"] == [auth_config.client_id]
            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"][0].encode()).digest())
                .decode()
                .rstrip("=")
            )
            assert challenge == authorizations[-1]["code_challenge"][0]
            exchanges.append(form)
            access = jwt.encode(
                {
                    "iss": auth_config.issuer,
                    "aud": auth_config.resource_url,
                    "sub": "alice",
                    "client_id": auth_config.client_id,
                    "scope": auth_config.scope,
                    "token_use": "access",
                    "exp": int(time.time()) + 300,
                },
                key,
                algorithm="RS256",
                headers={"kid": "test"},
            )
            return httpx2.Response(
                200,
                json={
                    "access_token": access,
                    "token_type": "Bearer",
                    "expires_in": 300,
                    "scope": f"openid {auth_config.scope}",
                },
            )

        auth = EXAMPLE["provider"](
            auth_config.resource_url,
            auth_config.client_id,
            auth_config.issuer,
            auth_config.scope,
            Login(),
        )
        async with (
            app.router.lifespan_context(app),
            httpx2.AsyncClient(
                auth=auth, transport=httpx2.MockTransport(route), follow_redirects=False
            ) as http,
            streamable_http_client(auth_config.resource_url, http_client=http) as (read, write),
            ClientSession(read, write) as client,
        ):
            await client.initialize()
            projects = await client.call_tool("list_projects", {})
            assert not projects.is_error
            assert [p["id"] for p in projects.structured_content["projects"]] == ["alpha"]
            assert len(authorizations) == len(exchanges) == 1
            # Quick supplies only the copied HTTP header, not an OAuth provider.
            token = await auth.context.storage.get_tokens()
            copied = json.loads(quick_config(auth_config.resource_url, token))["mcpServers"][
                "Knoria"
            ]
            async with (
                httpx2.AsyncClient(
                    transport=httpx2.MockTransport(route),
                    headers=copied["headers"],
                    follow_redirects=False,
                ) as quick_http,
                streamable_http_client(copied["url"], http_client=quick_http) as (qr, qw),
                ClientSession(qr, qw) as quick_client,
            ):
                await quick_client.initialize()
                quick_projects = await quick_client.call_tool("list_projects", {})
                assert not quick_projects.is_error
                assert [p["id"] for p in quick_projects.structured_content["projects"]] == ["alpha"]
            assert len(authorizations) == len(exchanges) == 1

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
