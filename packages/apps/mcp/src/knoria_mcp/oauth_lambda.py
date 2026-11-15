"""The authorization API is served only through the authenticated CloudFront origin."""

import asyncio
import hashlib
import hmac
import logging
from typing import Any

from mangum import Mangum

from application.settings import get_settings
from knoria_mcp.oauth_runtime import create_app

log = logging.getLogger(__name__)


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    settings = get_settings()
    digest = settings.origin_digest
    headers = event.get("headers") or {}
    sent = next(
        (str(value) for key, value in headers.items() if key.lower() == "x-knoria-origin"), ""
    )
    verified = bool(digest) and hmac.compare_digest(
        hashlib.sha256(sent.encode()).hexdigest(), digest
    )
    if not verified and settings.origin_check != "off":
        log.warning("oauth.origin_unverified", extra={"check": settings.origin_check})
    if not verified and settings.origin_check == "enforce":
        return {
            "statusCode": 403,
            "headers": {"content-type": "application/json"},
            "body": '{"error":"forbidden"}',
        }
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = None
    if loop is None or loop.is_closed():
        asyncio.set_event_loop(asyncio.new_event_loop())
    safe_headers = {
        key: value
        for key, value in headers.items()
        if key.lower() != "x-knoria-origin"
        and (verified or key.lower() != "cloudfront-viewer-address")
    }
    if not verified:
        # During rotation, an unverified caller cannot choose a fresh IP budget by
        # spoofing CloudFront's header. All such requests share one fingerprint.
        safe_headers["cloudfront-viewer-address"] = "0.0.0.0:0"
    return Mangum(create_app(), lifespan="off")(event | {"headers": safe_headers}, context)
