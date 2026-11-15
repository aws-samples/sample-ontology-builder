"""AWS Lambda entry point. CloudFront forwards /api/* to the HTTP API unchanged.

Only CloudFront reaches the app: its origin request carries x-knoria-origin, a secret
the stack makes (OriginVerify). CloudFront gets the plaintext version; this function
gets only its deployment-time SHA-256 digest. A request without it came to the execute-api
address past CloudFront and its web
ACL, and is refused here before the app reads it. The header goes no further than this.
KNORIA_ORIGIN_CHECK=report answers such a request and logs it (the first deploy, while
CloudFront and the function take the secret in either order); off checks nothing.

What it answers is at most LIMIT as the runtime posts it: a larger response is not posted
(the runtime's 413) and its caller is told only of an error. One past NEAR is logged
(response.large) and counted (ApiResponseBytes), while it still goes; one past LIMIT is
answered as an error that says so (response.too_large). A value that grows with the
project is read a page at a time (knowledge.py /pages): 2026-10-11 a project's knowledge
(202 tables in three languages) was 7.5 MB here, and its screen could not load it.
"""

import hashlib
import hmac
import json
import logging
from typing import Any

from mangum import Mangum

from adapters.execution import logs
from application.questions.emf import say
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
# The most a Lambda answers synchronously: its response as JSON, as the runtime posts it
# (Python 3.12 and later write characters past ASCII as they are, UTF-8).
LIMIT = 6_291_556
NEAR = 4_500_000
# Each character of a body at most 6 bytes as posted (a control character escaped as
# \u00XX): a body shorter than this cannot be NEAR, and is not measured.
_UNMEASURED = (NEAR - 64_000) // 6
_TOO_LARGE = {
    "statusCode": 500,
    "headers": {"content-type": "application/json"},
    "body": json.dumps(
        {"detail": "응답이 한 번에 보낼 수 있는 크기를 넘었습니다. 관리자에게 알려 주세요."},
        ensure_ascii=False,
    ),
}


def posted_bytes(response: dict[str, Any]) -> int:
    """The response's size as the runtime posts it."""
    return len(json.dumps(response, ensure_ascii=False).encode())


def _within_limit(response: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    body = response.get("body")
    if not isinstance(body, str) or len(body) < _UNMEASURED:
        return response
    size = posted_bytes(response)
    if size <= NEAR:
        return response
    context = event.get("requestContext") or {}
    method = (context.get("http") or {}).get("method", "")
    say({"ApiResponseBytes": size}, {"ApiResponseBytes": "Bytes"}, [[]], {})
    if size <= LIMIT:
        log.warning(
            "response.large",
            extra={"method": method, "path": event.get("rawPath", ""), "bytes": size},
        )
        return response
    log.error(
        "response.too_large",
        extra={"method": method, "path": event.get("rawPath", ""), "bytes": size},
    )
    return _TOO_LARGE


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    settings = get_settings()
    headers = {k: v for k, v in (event.get("headers") or {}).items() if k.lower() != HEADER}
    sent = next((v for k, v in (event.get("headers") or {}).items() if k.lower() == HEADER), "")
    digest = settings.origin_digest
    verified = bool(digest) and hmac.compare_digest(
        hashlib.sha256(sent.encode()).hexdigest(), digest
    )
    if not verified and settings.origin_check != "off":
        log.warning(
            "origin.unverified",
            extra={
                "check": settings.origin_check,
                "configured": bool(digest),
                "sent": bool(sent),
                "request_id": getattr(context, "aws_request_id", ""),
            },
        )
        if settings.origin_check == "enforce":
            return _REFUSED
    return _within_limit(_app(event | {"headers": headers}, context), event)
