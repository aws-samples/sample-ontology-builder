"""Authenticated remote MCP with an in-process API bridge and no forwarded bearer token."""

import json
import os
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from types import SimpleNamespace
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
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from adapters.persistence.mcp_oauth import DynamoOAuthState
from application.mcp_oauth.connections import Connections
from application.settings import get_settings
from knoria_mcp.auth import AuthConfig
from knoria_mcp.oauth_public_keys import KeyUnavailable, PublicKeys
from knoria_mcp.oauth_verifier import KnoriaTokenVerifier

# Where the verifier keeps its connection store when no API app is built (Lambda): checking
# a token needs that store, not the API's routes and services.
_STATE = SimpleNamespace()


def connections(api: FastAPI | None = None) -> Connections:
    state = api.state if api is not None else _STATE
    if getattr(state, "mcp_connections", None) is None:
        table = get_settings().mcp_auth_table_name
        if not table:
            raise ValueError("The MCP authorization state table is required.")
        state.mcp_connections = Connections(DynamoOAuthState(table), lambda: int(time.time()))
    return cast(Connections, state.mcp_connections)


def build_token_verifier(api: FastAPI | None, config: AuthConfig) -> KnoriaTokenVerifier:
    key_arns = json.loads(os.environ["KNORIA_MCP_PUBLIC_KEYS"])
    if (
        not isinstance(key_arns, dict)
        or set(key_arns) != set(config.allowed_key_ids)
        or not all(isinstance(arn, str) and arn for arn in key_arns.values())
    ):
        raise ValueError("The verification key ring must match the published keys.")
    return KnoriaTokenVerifier(
        config.issuer,
        config.resource_url,
        set(config.allowed_key_ids),
        connections(api),
        keys=PublicKeys(key_arns),
        now=lambda: int(time.time()),
    )


class ProjectScopedApi(KnoriaApi):
    """Every tool and resource goes through this gate, including guessed project IDs."""

    @staticmethod
    def allowed() -> list[str] | None:
        token = get_access_token()
        if token is None:
            raise ApiError(401, "MCP authentication is required.")
        claims = token.claims or {}
        if "project_ids" not in claims:
            raise ApiError(401, "A verified connection scope is required.")
        projects = claims["project_ids"]
        if projects is not None and (
            not isinstance(projects, list)
            or not projects
            or any(not isinstance(project, str) or not project for project in projects)
        ):
            raise ApiError(401, "Invalid connection scope.")
        return projects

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


class Deferred:
    """The API app the tools call, built on the first tool call. initialize and tools/list
    use none of it, and building it (its imports, stores and clients) was most of a cold
    start: a client's tool listing on a new instance outlasted its timeout."""

    def __init__(self, build: Callable[[], ASGIApp]) -> None:
        self.build: Callable[[], ASGIApp] = build
        self.app: ASGIApp | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.app is None:
            self.app = self.build()
        await self.app(scope, receive, send)


def private_api(api: FastAPI, config: AuthConfig) -> FastAPI:
    """Reuse API routes, stores and authorization rules without serving those routes publicly."""
    from knoria_api.auth import Principal
    from knoria_api.mcp_bridge import private_api as scoped_api

    async def principal() -> Principal:
        token = get_access_token()
        if (
            token is None
            or not token.subject
            or not token.client_id
            or not isinstance((token.claims or {}).get("connection_id"), str)
            or not (token.claims or {}).get("connection_id")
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


def default_backend() -> FastAPI:
    from knoria_api.mcp_backend import backend

    return backend()


def create_app(
    *,
    api: FastAPI | Callable[[], FastAPI] | None = None,
    config: AuthConfig | None = None,
    token_verifier: TokenVerifier | None = None,
) -> Starlette:
    """`api` may be a factory, called on the first tool call (Deferred)."""
    resolved = config or AuthConfig.from_env()
    built = api if isinstance(api, FastAPI) else None
    factory: Callable[[], FastAPI] = default_backend
    if built is not None:
        factory = lambda: built  # noqa: E731 (bound to the app given)
    elif api is not None:
        factory = cast(Callable[[], FastAPI], api)
    internal = Deferred(lambda: private_api(factory(), resolved))
    config = resolved
    # ASGITransport never contacts a network address; there is no Authorization header.
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=internal, raise_app_exceptions=False),
        base_url="http://knoria.internal",
        follow_redirects=False,
    )
    server = build_server(
        ProjectScopedApi(client),
        wait_s=0,
        token_verifier=token_verifier or build_token_verifier(built, config),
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

    async def unavailable_key(request: Request, call_next: Any) -> Any:
        try:
            return await call_next(request)
        except KeyUnavailable:
            return JSONResponse(
                {"error": "temporarily_unavailable"},
                status_code=503,
                headers={"Cache-Control": "no-store", "Retry-After": "2"},
            )

    async def no_event_stream(request: Request, call_next: Any) -> Any:
        # Lambda sends a response only when the function returns, so the server-sent event
        # stream the SDK opens on GET reached no client and ran to the function timeout
        # (28 s), holding a client's tool listing behind it. A stateless JSON server
        # answers 405 (MCP streamable HTTP). Without credentials the 401 login challenge,
        # which clients discover the authorization server by, is left to the SDK.
        if (
            request.method == "GET"
            and request.url.path == config.path
            and request.headers.get("authorization")
        ):
            return Response(status_code=405, headers={"Allow": "POST", "Cache-Control": "no-store"})
        return await call_next(request)

    app.add_middleware(BaseHTTPMiddleware, dispatch=unavailable_key)
    app.add_middleware(BaseHTTPMiddleware, dispatch=no_event_stream)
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
