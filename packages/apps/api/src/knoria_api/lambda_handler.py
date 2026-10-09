"""AWS Lambda entry point. CloudFront forwards /api/* to the HTTP API unchanged.

Only CloudFront reaches the app: its origin request carries x-knoria-origin, a secret
the stack makes (OriginVerify) and gives both CloudFront and this function at deploy
time. A request without it came to the execute-api address past CloudFront and its web
ACL, and is refused here before the app reads it. The header goes no further than this.
KNORIA_ORIGIN_CHECK=report answers such a request and logs it (the first deploy, while
CloudFront and the function take the secret in either order); off checks nothing.
"""

import hmac
import logging
from typing import Any

from mangum import Mangum

from adapters.execution import logs
from application.settings import get_settings
from knoria_api.app import create_app

logs.configure()
log = logging.getLogger(__name__)

HEADER = "x-knoria-origin"
_app = Mangum(create_app(), lifespan="off", api_gateway_base_path="/api")
_REFUSED = {
    "statusCode": 403,
    "headers": {"content-type": "application/json"},
    "body": '{"detail":"Forbidden"}',
}


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    settings = get_settings()
    headers = {k: v for k, v in (event.get("headers") or {}).items() if k.lower() != HEADER}
    sent = next((v for k, v in (event.get("headers") or {}).items() if k.lower() == HEADER), "")
    secret = settings.origin_secret
    verified = bool(secret) and hmac.compare_digest(sent.encode(), secret.encode())
    if not verified and settings.origin_check != "off":
        log.warning(
            "origin.unverified",
            extra={"check": settings.origin_check, "configured": bool(secret), "sent": bool(sent)},
        )
        if settings.origin_check == "enforce":
            return _REFUSED
    return _app(event | {"headers": headers}, context)
