"""Authenticated remote MCP with an in-process API bridge and no forwarded bearer token."""

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.middleware.cors import CORSMiddleware

from application.settings import Settings, get_settings
from knoria_api import documents, knowledge, projects, questions
from knoria_api.app import create_app as create_api
from knoria_api.auth import Principal, Unauthenticated, current_principal
from knoria_mcp.api import KnoriaApi
from knoria_mcp.auth import AuthConfig, CognitoTokenVerifier
from knoria_mcp.server import build_server


class NoBearerAuthenticator:
    """The private API gets an already-verified principal, never a static/user bearer."""

    def authenticate(self, authorization: str) -> Principal:
        raise Unauthenticated("MCP requires a verified request principal")


def backend(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    if not all(
        (
            settings.table_name,
            settings.artifact_bucket,
            settings.document_bucket,
            settings.question_function_name,
        )
    ):
        raise ValueError("Remote MCP requires deployed stores and the question worker.")
    return create_api(settings, authenticator=NoBearerAuthenticator())


def private_api(api: FastAPI, config: AuthConfig) -> FastAPI:
    """Reuse API routes, stores and authorization rules without serving those routes publicly."""
    private = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    private.state = api.state
    private.exception_handlers.update(api.exception_handlers)

    async def principal() -> Principal:
        token = get_access_token()
        if (
            token is None
            or not token.subject
            or token.client_id != config.client_id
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

    # Static override, request-local value. Never set an identity on app.state.
    private.dependency_overrides[current_principal] = principal
    for router in (projects.router, knowledge.router, documents.router, questions.router):
        private.include_router(router)
    return private


def create_app(
    *,
    api: FastAPI | None = None,
    config: AuthConfig | None = None,
    token_verifier: TokenVerifier | None = None,
) -> Starlette:
    config = config or AuthConfig.from_env()
    internal = private_api(api if api is not None else backend(), config)
    # ASGITransport never contacts a network address; there is no Authorization header.
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=internal, raise_app_exceptions=False),
        base_url="http://knoria.internal",
        follow_redirects=False,
    )
    server = build_server(
        KnoriaApi(client),
        wait_s=0,
        token_verifier=token_verifier or CognitoTokenVerifier(config),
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
