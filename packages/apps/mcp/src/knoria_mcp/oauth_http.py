"""HTTP adapter around the SDK provider and Knoria's browser consent flow."""

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
from collections.abc import Awaitable, Callable
from typing import Any, cast
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.handlers.register import RegistrationHandler
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.middleware.client_auth import AuthenticationError, ClientAuthenticator
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import ClientRegistrationOptions
from mcp.server.transport_security import RequestBodyLimitMiddleware
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from application.mcp_oauth.connections import (
    AccountDisabled,
    AuditContext,
    ConcurrentState,
    ConnectionLimit,
    IdentityStatusStale,
    Scope,
    audit_change,
)
from application.mcp_oauth.rate_limits import RateLimited, ingress_limits
from application.mcp_oauth.state import Change, Key
from application.mcp_oauth.tokens import SCOPE, InvalidGrant
from application.refusals import Refused
from core.languages import Language
from knoria_mcp.oauth_client_cache import MetadataUnavailable
from knoria_mcp.oauth_login import BadLogin
from knoria_mcp.oauth_pages import consent_page, failure_page
from knoria_mcp.oauth_provider import BoundRefresh, Provider, RequestContext, current_request

COOKIE = "__Secure-knoria-mcp"
COOKIE_PATH = "/oauth/mcp"
MAX_FLOW_COOKIES = 8


def cookie_name(raw_flow: str) -> str:
    slot, separator, _ = raw_flow.partition(".")
    if not separator or slot not in {str(index) for index in range(MAX_FLOW_COOKIES)}:
        raise BadLogin
    return f"{COOKIE}-{slot}"


def flow_cookie(request: Request, raw: str) -> str:
    value = request.cookies.get(cookie_name(raw), "")
    stamp, separator, secret = value.partition(".")
    return secret if separator and stamp.isdigit() and len(secret) <= 64 else ""


def clear_cookie(response: Response, raw: str) -> None:
    response.delete_cookie(
        cookie_name(raw), path=COOKIE_PATH, secure=True, httponly=True, samesite="lax"
    )


def set_flow_cookie(response: Response, request: Request, raw: str, secret: str, now: int) -> None:
    # Upgrade cleanup for the previous, unbounded name format.
    for name in request.cookies:
        if re.fullmatch(re.escape(COOKIE) + r"-[a-f0-9]{64}", name):
            response.delete_cookie(
                name, path=COOKIE_PATH, secure=True, httponly=True, samesite="lax"
            )
    response.set_cookie(
        cookie_name(raw),
        f"{now}.{secret}",
        max_age=600,
        secure=True,
        httponly=True,
        samesite="lax",
        path=COOKIE_PATH,
    )


def browser_slot(request: Request) -> int:
    occupied: list[tuple[int, int]] = []
    for index in range(MAX_FLOW_COOKIES):
        value = request.cookies.get(f"{COOKIE}-{index}")
        if value is None:
            return index
        stamp = value.partition(".")[0]
        occupied.append((int(stamp) if stamp.isdigit() else 0, index))
    return min(occupied)[1]


PREFIX = "/oauth/mcp"
log = logging.getLogger(__name__)
PUBLIC_CORS = {
    "/.well-known/oauth-authorization-server",
    f"{PREFIX}/jwks.json",
    f"{PREFIX}/token",
    f"{PREFIX}/register",
    f"{PREFIX}/revoke",
}


LANGUAGE_COOKIE = "__Host-knoria-language"


def language(request: Request) -> Language:
    # Chosen on this page, then the person's choice kept in this browser (here or in the
    # web app, LANGUAGE_COOKIE), then the app's hint, then the browser's own language.
    preference = (
        request.query_params.get("lang")
        or request.cookies.get(LANGUAGE_COOKIE)
        or request.query_params.get("ui_locales")
        or request.headers.get("accept-language", "en")
    )
    value = preference.lower().split(",", 1)[0].split(" ", 1)[0].split("-", 1)[0]
    return value if value in {"ko", "en", "ja"} else "en"  # type: ignore[return-value]


def error(code: str, status: int, *, retry: int | None = None) -> JSONResponse:
    response = JSONResponse(
        {"error": code}, status_code=status, headers={"Cache-Control": "no-store"}
    )
    if retry is not None:
        response.headers["Retry-After"] = str(retry)
    return response


def unique_pairs(
    pairs: list[tuple[str, Any]], *, repeated: set[str] | None = None
) -> dict[str, str]:
    result: dict[str, str] = {}
    if len(pairs) > 128:
        raise ValueError("Too many parameters.")
    for key, value in pairs:
        if not isinstance(value, str) or len(value) > 16000:
            raise ValueError("Invalid parameter.")
        if key in result and key not in (repeated or set()):
            raise ValueError("Repeated parameter.")
        result[key] = value
    return result


def fingerprint(request: Request, secret: str, local: bool, *, ipv6_prefix: int = 64) -> str:
    if local:
        address = request.client.host if request.client else "127.0.0.1"
    else:
        # CloudFront must generate this header; the Lambda first verifies the origin
        # secret. Never trust an arbitrary first X-Forwarded-For address.
        viewer = request.headers.get("cloudfront-viewer-address", "")
        address, separator, port = viewer.rpartition(":")
        if not separator or not port.isdigit():
            raise RuntimeError("Trusted viewer address is unavailable.")
        address = address.strip("[]")
    parsed = ipaddress.ip_address(address)
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped:
        parsed = parsed.ipv4_mapped
    normalized = str(
        ipaddress.ip_network((parsed, ipv6_prefix), strict=False)
        if isinstance(parsed, ipaddress.IPv6Address)
        else parsed
    )
    return hmac.new(secret.encode(), normalized.encode(), hashlib.sha256).hexdigest()


def create_http_app(
    provider: Provider,
    origin: str,
    cognito_domain: str,
    ip_key: Callable[[], str],
    jwks: Callable[[], dict[str, Any]],
    *,
    allowed_hosts: set[str],
    local: bool = False,
) -> Starlette:
    authenticator = ClientAuthenticator(provider)
    authorize_handler = AuthorizationHandler(provider)
    token_handler = TokenHandler(provider, authenticator)
    register_handler = RegistrationHandler(
        provider,
        ClientRegistrationOptions(enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE]),
    )

    async def metadata(_request: Request) -> Response:
        return JSONResponse(
            {
                "issuer": origin,
                "authorization_endpoint": f"{origin}{PREFIX}/authorize",
                "token_endpoint": f"{origin}{PREFIX}/token",
                "registration_endpoint": f"{origin}{PREFIX}/register",
                "revocation_endpoint": f"{origin}{PREFIX}/revoke",
                "jwks_uri": f"{origin}{PREFIX}/jwks.json",
                "scopes_supported": [SCOPE],
                "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": ["none"],
                "revocation_endpoint_auth_methods_supported": ["none"],
                "client_id_metadata_document_supported": bool(provider.clients.cache.documents),
                "authorization_response_iss_parameter_supported": True,
            },
            headers={"Cache-Control": "public, max-age=60"},
        )

    async def keys(_request: Request) -> Response:
        return JSONResponse(
            await asyncio.to_thread(jwks), headers={"Cache-Control": "public, max-age=60"}
        )

    async def authorize(request: Request) -> Response:
        current_request.get().browser_slot = browser_slot(request)
        response = await authorize_handler.handle(request)
        # The SDK adds state to an authorization error but not RFC 9207 issuer.
        destination = response.headers.get("location")
        if destination:
            parsed = urlsplit(destination)
            values = dict(parse_qsl(parsed.query, keep_blank_values=True))
            if "error" in values:
                if (
                    current_request.get().parameters.get("client_id")
                    not in provider.clients.first_party_ids
                ):
                    return failure_page(origin, language=language(request), status=400)
                values["iss"] = origin
                response.headers["location"] = urlunsplit(
                    (parsed.scheme, parsed.netloc, parsed.path, urlencode(values), parsed.fragment)
                )
            elif parsed.path == f"{PREFIX}/consent" and parsed.netloc == urlsplit(origin).netloc:
                raw = values.get("flow", "")
                binding = await asyncio.to_thread(provider.logins.bind_browser, raw)
                set_flow_cookie(response, request, raw, binding, provider.tokens.now())
        return response

    async def token(request: Request) -> Response:
        params = current_request.get().parameters
        if params.get("grant_type") == "authorization_code":
            verifier = params.get("code_verifier", "")
            if not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier):
                return error("invalid_grant", 400)
        response = cast(Response, await token_handler.handle(request))
        if response.status_code in {400, 401}:
            await provider._invalid_grant()
        return response

    async def register(request: Request) -> Response:
        # Reject duplicate JSON fields and unsupported authentication before the SDK can
        # mint a secret. Public clients explicitly request none; secrets are never stored.
        def pairs(values: list[tuple[str, Any]]) -> dict[str, Any]:
            if len(dict(values)) != len(values):
                raise ValueError("Duplicate client metadata.")
            return dict(values)

        data = json.loads(await request.body(), object_pairs_hook=pairs)
        if not isinstance(data, dict) or data.get("token_endpoint_auth_method") != "none":
            return error("invalid_client_metadata", 400)
        return await register_handler.handle(request)

    async def revoke(request: Request) -> Response:
        # The SDK's RevocationRequest requires client_secret even for a public client.
        # Reuse its client authentication/provider without that incompatible request model.
        try:
            client = await authenticator.authenticate_request(request)
        except AuthenticationError:
            return error("invalid_client", 401)
        params = current_request.get().parameters
        raw = params.get("token")
        if not raw:
            return error("invalid_request", 400)
        loaded: AccessToken | BoundRefresh | None = await provider.load_access_token(raw)
        if loaded is None:
            loaded = await provider.load_refresh_token(client, raw)
        if loaded is not None and loaded.client_id == client.client_id:
            await provider.revoke_token(loaded)
        return Response(status_code=200, headers={"Cache-Control": "no-store"})

    async def page(request: Request, *, message: str | None = None, status: int = 200) -> Response:
        raw = current_request.get().parameters.get("flow", "")
        flow, cookie, csrf = await asyncio.to_thread(
            provider.logins.view, raw, flow_cookie(request, raw) or None
        )
        projects = (
            [
                (project.id, project.name)
                for project, _ in await asyncio.to_thread(
                    provider.logins.projects.list_for, flow.owner
                )
            ]
            if flow.owner
            else []
        )
        response = consent_page(
            flow,
            raw,
            csrf,
            projects,
            origin,
            cognito_domain,
            error=message,
            status=status,
            start_nonce=cookie if flow.stage == "start" else None,
            # Chosen on the page (a link or the form's hidden field); the flow's otherwise.
            language=current_request.get().parameters.get("lang") or flow.language,
        )
        # Consent GETs do not set or replace the browser binding created by authorize.
        # A preview can read an independent form, but cannot submit it without that cookie.
        chosen = request.query_params.get("lang")
        if chosen in {"ko", "en", "ja"}:
            # One fixed name, read by the web app too: remembered for the next connection.
            response.set_cookie(
                LANGUAGE_COOKIE, chosen, max_age=31536000, path="/", secure=True, samesite="lax"
            )
        return response

    async def consent(request: Request) -> Response:
        if request.method == "GET":
            return await page(request)
        if request.headers.get("origin") != origin:
            return error("invalid_request", 403)
        context = current_request.get()
        params = context.parameters
        raw, csrf = params.get("flow", ""), params.get("csrf", "")
        cookie = flow_cookie(request, raw)
        action = params.get("action")
        if action == "login":
            url, cookie = await asyncio.to_thread(
                provider.logins.begin,
                raw,
                cookie,
                csrf,
                context.audit,
                start_nonce=params.get("start_nonce"),
                language=params.get("lang"),
            )
            response = RedirectResponse(url, status_code=303, headers={"Cache-Control": "no-store"})
            set_flow_cookie(response, request, raw, cookie, provider.tokens.now())
            return response
        elif action == "deny":
            url = await asyncio.to_thread(
                provider.logins.deny,
                raw,
                cookie,
                csrf,
                context.audit,
                start_nonce=params.get("start_nonce"),
            )
        elif action == "approve":
            try:
                mode = params.get("mode")
                if mode == "all":
                    scope = Scope(mode="all")
                elif mode == "current":
                    scope = Scope(mode="selected", project_ids=(params.get("current_project", ""),))
                elif mode == "selected":
                    form = await request.form()
                    scope = Scope(
                        mode="selected",
                        project_ids=tuple(str(value) for value in form.getlist("project_ids")),
                    )
                else:
                    raise ValueError("Choose an explicit scope.")
                url = await asyncio.to_thread(
                    provider.logins.consent, raw, cookie, csrf, scope, context.audit
                )
            except ConnectionLimit:
                if request.headers.get("accept") == "application/json":
                    return JSONResponse(
                        {"error": "connection_limit_reached", "limit": 50, "active_count": 50},
                        status_code=409,
                        headers={"Cache-Control": "no-store"},
                    )
                return await page(request, message="limit", status=409)
            except Refused, ValidationError, ValueError:
                return await page(request, message="scope_failed", status=400)
        else:
            return error("invalid_request", 400)
        response = RedirectResponse(url, status_code=303, headers={"Cache-Control": "no-store"})
        clear_cookie(response, raw)
        return response

    async def callback(request: Request) -> Response:
        params = current_request.get().parameters
        state = params.get("state", "")
        raw = await asyncio.to_thread(provider.logins.callback_flow, state)
        previous_cookie = flow_cookie(request, raw)
        if "error" in params:
            url = await asyncio.to_thread(
                provider.logins.fail_callback,
                state,
                previous_cookie,
                current_request.get().audit,
                denied=params["error"] == "access_denied",
            )
            response = RedirectResponse(url, status_code=303, headers={"Cache-Control": "no-store"})
            clear_cookie(response, raw)
            return response
        try:
            raw, cookie = await asyncio.to_thread(
                provider.logins.callback,
                state,
                params.get("code", ""),
                previous_cookie,
                current_request.get().audit,
            )
        except BadLogin:
            url = await asyncio.to_thread(
                provider.logins.fail_callback,
                state,
                previous_cookie,
                current_request.get().audit,
            )
            response = RedirectResponse(url, status_code=303, headers={"Cache-Control": "no-store"})
            clear_cookie(response, raw)
            return response
        response = RedirectResponse(
            f"{origin}{PREFIX}/consent?flow={raw}",
            status_code=303,
            headers={"Cache-Control": "no-store"},
        )
        set_flow_cookie(response, request, raw, cookie, provider.tokens.now())
        return response

    def endpoint(
        handler: Callable[[Request], Awaitable[Response]],
    ) -> Callable[[Request], Awaitable[Response]]:
        async def guarded(request: Request) -> Response:
            if request.headers.get("host") not in allowed_hosts:
                return error("invalid_request", 400)
            if request.method == "OPTIONS":
                response: Response = Response(status_code=204)
            else:
                context_token = None
                try:
                    if request.method == "GET":
                        parameters = unique_pairs(list(request.query_params.multi_items()))
                    elif request.url.path.endswith("/register"):
                        parameters = {}
                    else:
                        if (
                            request.headers.get("content-type", "").split(";")[0]
                            != "application/x-www-form-urlencoded"
                        ):
                            return error("invalid_request", 415)
                        form = await request.form(max_files=0, max_fields=128)
                        parameters = unique_pairs(
                            list(form.multi_items()),
                            repeated={"project_ids"}
                            if request.url.path.endswith("/consent")
                            else None,
                        )
                    public = request.url.path in {
                        "/.well-known/oauth-authorization-server",
                        f"{PREFIX}/jwks.json",
                    }
                    ip = (
                        "public"
                        if public
                        else fingerprint(request, await asyncio.to_thread(ip_key), local)
                    )
                    audit = AuditContext(
                        actor_type="anonymous",
                        request_id=secrets.token_hex(16),
                        ip_fingerprint=ip if not public else None,
                    )
                    context = RequestContext(
                        request.url.path,
                        parameters,
                        audit,
                        ip,
                        language=language(request),
                        project_hint=request.cookies.get("__Host-knoria-project-context"),
                    )
                    context_token = current_request.set(context)
                    if not public:
                        network = (
                            fingerprint(
                                request, await asyncio.to_thread(ip_key), local, ipv6_prefix=48
                            )
                            if not public
                            else None
                        )
                        context.network_fingerprint = network
                        await asyncio.to_thread(
                            provider.limits.charge, ingress_limits(request.url.path, ip)
                        )
                    response = await handler(request)
                except RateLimited as failure:
                    context = current_request.get()
                    now = provider.tokens.now()
                    # At most one durable denial event per IP/category/minute; an attack
                    # cannot turn every refused token attempt into a new audit row.
                    marker = f"RATE_AUDIT#{failure.category}#{context.ip_fingerprint}#{now // 60}"
                    try:
                        await asyncio.to_thread(
                            provider.tokens.store.commit,
                            [
                                Change(Key(marker), None, {"at": now}, now + 120),
                                audit_change(
                                    now, context.audit, "rate.denied", None, reason=failure.category
                                ),
                            ],
                        )
                    except Exception as audit_failure:
                        log.error(
                            "oauth.audit_unavailable",
                            extra={
                                "failure_type": type(audit_failure).__name__,
                            },
                        )
                        response = error("temporarily_unavailable", 503, retry=5)
                    else:
                        response = error("rate_limit_exceeded", 429, retry=failure.retry_after)
                except BadLogin, InvalidGrant, AccountDisabled:
                    response = failure_page(origin, language=language(request))
                except ValueError, ValidationError:
                    response = error("invalid_request", 400)
                except MetadataUnavailable:
                    response = error("temporarily_unavailable", 503, retry=5)
                except ConcurrentState:
                    response = error("temporarily_unavailable", 503, retry=1)
                except IdentityStatusStale:
                    response = error("temporarily_unavailable", 503, retry=60)
                except Exception as failure:
                    # Never send provider diagnostics, request bodies, cookies or secrets.
                    log.error("oauth.unavailable", extra={"failure_type": type(failure).__name__})
                    response = error("temporarily_unavailable", 503, retry=5)
                finally:
                    if context_token is not None:
                        current_request.reset(context_token)
            if request.url.path in PUBLIC_CORS:
                response.headers.update(
                    {
                        "Access-Control-Allow-Origin": "*",
                        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                        "Access-Control-Allow-Headers": (
                            "Content-Type, Authorization, MCP-Protocol-Version"
                        ),
                    }
                )
            response.headers.setdefault("Cache-Control", "no-store")
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "same-origin"
            return response

        return guarded

    app = Starlette(
        routes=[
            Route(
                "/.well-known/oauth-authorization-server",
                endpoint(metadata),
                methods=["GET", "OPTIONS"],
            ),
            Route(f"{PREFIX}/jwks.json", endpoint(keys), methods=["GET", "OPTIONS"]),
            Route(f"{PREFIX}/authorize", endpoint(authorize), methods=["GET", "POST"]),
            Route(f"{PREFIX}/token", endpoint(token), methods=["POST", "OPTIONS"]),
            Route(f"{PREFIX}/register", endpoint(register), methods=["POST", "OPTIONS"]),
            Route(f"{PREFIX}/revoke", endpoint(revoke), methods=["POST", "OPTIONS"]),
            Route(f"{PREFIX}/consent", endpoint(consent), methods=["GET", "POST"]),
            Route(f"{PREFIX}/callback", endpoint(callback), methods=["GET"]),
        ]
    )
    app.add_middleware(RequestBodyLimitMiddleware, max_body_size=16384)
    return app
