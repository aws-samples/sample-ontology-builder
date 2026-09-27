"""Content security policy violations the browser reports, kept without what they carry.

Browsers post a violation without signing in: as `application/csp-report` (the CSP's
report-uri, the one the policy names) or as `application/reports+json` (the Reporting
API's format, accepted should a browser send it).
Three things are logged of each, nothing else: the blocked resource's origin (scheme
and host, never its path or query), the directive it broke, and the page's path
(never its query). A body over 8 KB is refused unread, and each address may post a
burst of reports and then one every few seconds.
"""

import json
import logging
import re
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Request, Response

log = logging.getLogger(__name__)

MAX_BODY_BYTES = 8 * 1024
# Reports read from one request; a page broken everywhere says so in its first few.
MAX_REPORTS = 20
CSP_REPORT = "application/csp-report"
REPORTS_JSON = "application/reports+json"

# What a browser names instead of a URL when no resource was loaded.
_KEYWORDS = {"inline", "eval", "wasm-eval", "trusted-types-policy", "trusted-types-sink"}
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]{0,30}$")
_DIRECTIVE = re.compile(r"^[a-z][a-z-]{0,39}$")
_MAX_PATH = 200

router = APIRouter()


class TokenBucket:
    """Per address: `burst` posts at once, then one every `every_s` seconds.

    In the process: each Lambda instance counts on its own, so an address spread across
    instances gets a few buckets; the web ACL's per-address limit holds across all of
    them. The least recently seen addresses are forgotten past `max_addresses`.
    """

    def __init__(
        self,
        burst: int = 20,
        every_s: float = 3.0,
        max_addresses: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.burst, self.every_s, self.max_addresses, self.clock = (
            burst,
            every_s,
            max_addresses,
            clock,
        )
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()

    def admit(self, address: str) -> bool:
        now = self.clock()
        tokens, then = self._buckets.pop(address, (float(self.burst), now))
        tokens = min(float(self.burst), tokens + (now - then) / self.every_s)
        admitted = tokens >= 1
        self._buckets[address] = (tokens - 1 if admitted else tokens, now)
        while len(self._buckets) > self.max_addresses:
            self._buckets.popitem(last=False)
        return admitted


def client_address(request: Request) -> str:
    """The viewer's address: the last X-Forwarded-For entry CloudFront added.

    API Gateway may append the address that reached it (CloudFront's); that one is
    passed over. Entries before CloudFront's are the client's own claims and ignored.
    """
    peer = request.client.host if request.client else ""
    forwarded = [a.strip() for a in request.headers.get("x-forwarded-for", "").split(",")]
    forwarded = [a for a in forwarded if a]
    if forwarded and forwarded[-1] == peer:
        forwarded.pop()
    return forwarded[-1] if forwarded else peer


def blocked_origin(value: Any) -> str:
    """Scheme and host of what was blocked; a keyword as it is; anything else, its scheme."""
    text = str(value or "").strip()
    if text in _KEYWORDS:
        return text
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return "other"
    scheme = parts.scheme.lower()
    if not _SCHEME.match(scheme):
        return "other"
    if scheme in {"http", "https", "ws", "wss"} and parts.hostname:
        return f"{scheme}://{parts.hostname}{f':{port}' if port else ''}"[:_MAX_PATH]
    # data:, blob:, an extension: the scheme says enough; the rest may identify someone.
    return f"{scheme}:"


def directive(effective: Any, violated: Any = None) -> str:
    """The directive's name alone (an older report names its whole value)."""
    for value in (effective, violated):
        name = str(value or "").strip().split(" ")[0].lower()
        if _DIRECTIVE.match(name):
            return name
    return "other"


def document_path(value: Any) -> str:
    try:
        path = urlsplit(str(value or "").strip()).path
    except ValueError:
        return ""
    return path[:_MAX_PATH]


def violations(kind: str, payload: Any) -> Iterator[dict[str, str]]:
    """The kept fields of each violation in a report body of `kind`."""
    if kind == CSP_REPORT:
        reports = [payload.get("csp-report")] if isinstance(payload, dict) else []
        for report in reports:
            if isinstance(report, dict):
                yield {
                    "blocked_origin": blocked_origin(report.get("blocked-uri")),
                    "directive": directive(
                        report.get("effective-directive"), report.get("violated-directive")
                    ),
                    "document_path": document_path(report.get("document-uri")),
                }
        return
    for report in payload if isinstance(payload, list) else []:
        if not isinstance(report, dict) or report.get("type") != "csp-violation":
            continue
        body = report.get("body")
        if isinstance(body, dict):
            yield {
                "blocked_origin": blocked_origin(body.get("blockedURL")),
                "directive": directive(body.get("effectiveDirective")),
                "document_path": document_path(body.get("documentURL")),
            }


@router.post("/csp-report", status_code=204, include_in_schema=False)
async def receive(request: Request) -> Response:
    """Not in the schema: browsers post here, the web app never calls it."""
    if not request.app.state.csp_reports.admit(client_address(request)):
        return Response(status_code=429)
    kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind not in {CSP_REPORT, REPORTS_JSON}:
        return Response(status_code=415)
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        return Response(status_code=413)
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            return Response(status_code=413)
    try:
        payload = json.loads(body)
    except ValueError:
        return Response(status_code=400)
    for index, violation in enumerate(violations(kind, payload)):
        if index >= MAX_REPORTS:
            break
        log.info("csp-violation", extra=violation)
    return Response(status_code=204)
