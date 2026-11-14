"""Authenticated remote MCP with an in-process API bridge and no forwarded bearer token."""

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast
from urllib.parse import unquote

import httpx
from fastapi import FastAPI, HTTPException
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings
from mcp_contract.api import ApiError, KnoriaApi
from mcp_contract.server import build_server
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from adapters.persistence.mcp_connections import DynamoMcpGrantStore
from application.mcp_connections import InMemoryMcpGrantStore, McpGrantStore
from application.settings import get_settings
from knoria_api.auth import Principal
from knoria_api.mcp_backend import backend
from knoria_api.mcp_bridge import private_api as scoped_api
from knoria_mcp.auth import AuthConfig, CognitoTokenVerifier


def connection_grants(api: FastAPI) -> McpGrantStore:
    """Also supports an API bundle built before the connection-creation route."""
    if not hasattr(api.state, "mcp_grants"):
        table = get_settings().table_name
        api.state.mcp_grants = DynamoMcpGrantStore(table) if table else InMemoryMcpGrantStore()
    return cast(McpGrantStore, api.state.mcp_grants)


class ProjectScopedApi(KnoriaApi):
    """Every tool and resource goes through this gate, including guessed project IDs."""

    @staticmethod
    def allowed() -> list[str] | None:
        token = get_access_token()
        if token is None:
            raise ApiError(401, "MCP authentication is required.")
        return (token.claims or {}).get("project_ids")

    def check_project(self, path: str) -> None:
        allowed = self.allowed()
        if allowed is not None:
            parts = path.split("/")
            if len(parts) < 3 or unquote(parts[2]) not in allowed:
                raise ApiError(403, "This connection is limited to its selected projects.")

    async def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if path != "/projects":
            self.check_project(path)
        result = await super().get(path, params)
        allowed = self.allowed()
        if path == "/projects" and allowed is not None:
            result = {**result, "projects": [p for p in result["projects"] if p["id"] in allowed]}
        return result

    async def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        self.check_project(path)
        return await super().post(path, body)


def private_api(api: FastAPI, config: AuthConfig) -> FastAPI:
    """Reuse API routes, stores and authorization rules without serving those routes publicly."""

    async def principal() -> Principal:
        token = get_access_token()
        if (
            token is None
            or not token.subject
            or (token.client_id != config.client_id and not (token.claims or {}).get("project_ids"))
            or token.resource != config.resource_url
            or (token.claims or {}).get("iss") != config.issuer
            or config.scope not in token.scopes
            or token.expires_at is None
            or token.expires_at <= time.time()
        ):
            raise HTTPException(401, "MCP authentication is required.")
        return Principal(
            sub=token.subject,
            username=str((token.claims or {}).get("username") or token.subject),
        )

    return scoped_api(api, principal)


def create_app(
    *,
    api: FastAPI | None = None,
    config: AuthConfig | None = None,
    token_verifier: TokenVerifier | None = None,
) -> Starlette:
    config = config or AuthConfig.from_env()
    api = api if api is not None else backend()
    internal = private_api(api, config)
    # ASGITransport never contacts a network address; there is no Authorization header.
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=internal, raise_app_exceptions=False),
        base_url="http://knoria.internal",
        follow_redirects=False,
    )
    server = build_server(
        ProjectScopedApi(client),
        wait_s=0,
        token_verifier=token_verifier
        or CognitoTokenVerifier(
            config,
            grants=connection_grants(api),
        ),
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(config.issuer),
            resource_server_url=AnyHttpUrl(config.resource_url),
            required_scopes=[config.scope],
        ),
    )
    app = server.streamable_http_app(
        streamable_http_path=config.path,
        stateless_http=True,
        json_response=True,
        max_request_body_size=256 * 1024,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=config.hosts,
            allowed_origins=config.origins,
        ),
    )
    original_lifespan = app.router.lifespan_context

    async def metadata(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "resource": config.resource_url,
                "authorization_servers": [config.issuer],
                "scopes_supported": [config.scope],
                "bearer_methods_supported": ["header"],
                "knoria_project_scopes": True,
            },
            headers={"Cache-Control": "no-store"},
        )

    app.router.routes.insert(
        0,
        Route(
            f"/.well-known/oauth-protected-resource{config.path}",
            metadata,
            methods=["GET"],
        ),
    )

    @asynccontextmanager
    async def lifespan(application: Starlette) -> AsyncIterator[Any]:
        async with client, original_lifespan(application) as state:
            yield state

    app.router.lifespan_context = lifespan
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.origins,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Accept",
            "Mcp-Session-Id",
            "MCP-Protocol-Version",
        ],
        expose_headers=["WWW-Authenticate", "Mcp-Session-Id", "MCP-Protocol-Version"],
    )
    return app
