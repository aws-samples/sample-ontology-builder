"""A stateless MCP endpoint on Lambda; each invocation gets its own HTTP session manager."""

import asyncio
import hashlib
import hmac
import logging
from functools import cache
from typing import Any

from fastapi import FastAPI
from mangum import Mangum

from adapters.execution import logs
from application.settings import get_settings
from knoria_mcp.auth import AuthConfig
from knoria_mcp.oauth_verifier import KnoriaTokenVerifier
from knoria_mcp.remote import build_token_verifier, create_app

logs.configure()
log = logging.getLogger(__name__)
HEADER = "x-knoria-origin"


@cache
def services() -> FastAPI:
    # Imported and built on the first tool call only (remote.Deferred), not at cold start.
    from knoria_api.mcp_backend import backend

    return backend()


@cache
def verifier() -> KnoriaTokenVerifier:
    return build_token_verifier(None, AuthConfig.from_env())


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    settings = get_settings()
    sent = next(
        (value for key, value in (event.get("headers") or {}).items() if key.lower() == HEADER),
        "",
    )
    verified = bool(settings.origin_digest) and hmac.compare_digest(
        hashlib.sha256(str(sent).encode()).hexdigest(), settings.origin_digest
    )
    if not verified and settings.origin_check != "off":
        log.warning("mcp.origin_unverified", extra={"check": settings.origin_check})
        if settings.origin_check == "enforce":
            return {
                "statusCode": 403,
                "headers": {"content-type": "application/json"},
                "body": '{"detail":"Forbidden"}',
            }
    headers = {
        key: value for key, value in (event.get("headers") or {}).items() if key.lower() != HEADER
    }
    # A Lambda may be warm while its prior event loop is gone. MCP's session manager
    # and AsyncClient belong to this invocation, not to a cached event loop.
    app = create_app(api=services, config=AuthConfig.from_env(), token_verifier=verifier())
    # Python 3.14 no longer supplies a default loop to Mangum's synchronous adapter.
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = None
    if loop is None or loop.is_closed():
        asyncio.set_event_loop(asyncio.new_event_loop())
    return Mangum(app, lifespan="on")(event | {"headers": headers}, context)
