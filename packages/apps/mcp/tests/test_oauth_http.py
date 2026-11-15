import asyncio
import base64
import hashlib
import re
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyUrl
from starlette.testclient import TestClient

from application.mcp_oauth.connections import AuditContext, Scope
from application.mcp_oauth.rate_limits import RateLimits
from application.mcp_oauth.state import MemoryStateStore
from application.mcp_oauth.tokens import Tokens
from application.projects.repository import InMemoryProjectRepository, Project
from knoria_mcp.oauth_clients import Clients
from knoria_mcp.oauth_http import create_http_app
from knoria_mcp.oauth_login import Logins
from knoria_mcp.oauth_provider import Provider
from knoria_mcp.oauth_verifier import KnoriaTokenVerifier

from .test_oauth_login import Cipher, Identity

ORIGIN = "https://knoria.example"
RESOURCE = f"{ORIGIN}/api/mcp"
CALLBACK = "http://127.0.0.1:59201/callback"
VERIFIER = "v" * 43
CONTEXT = AuditContext(actor_type="user", actor_id="alice", request_id="http-test")


@pytest.fixture
def setup():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    class Signer:
        def sign(self, claims):
            return jwt.encode(
                claims, key, algorithm="RS256", headers={"kid": "test", "typ": "at+jwt"}
            )

    def now():
        return int(time.time())

    store = MemoryStateStore()
    clients = Clients(store, now, ORIGIN, lambda _: {})
    clients.register(
        OAuthClientInformationFull(
            client_id="app",
            client_name="Test app",
            application_type="native",
            token_endpoint_auth_method="none",
            redirect_uris=[AnyUrl("http://127.0.0.1/callback")],
            scope="mcp:access",
        ),
        CONTEXT,
    )
    tokens = Tokens(store, Signer(), now, ORIGIN, RESOURCE)
    verifier = KnoriaTokenVerifier(
        ORIGIN,
        RESOURCE,
        {"test"},
        tokens.connections,
        keys=SimpleNamespace(
            get_signing_key_from_jwt=lambda _: SimpleNamespace(key=key.public_key())
        ),
        now=now,
    )
    projects = InMemoryProjectRepository()
    projects.create(Project("one", "One", "", datetime.now(UTC), datetime.now(UTC)), "alice")
    projects.create(Project("hidden", "Hidden", "", datetime.now(UTC), datetime.now(UTC)), "bob")
    identity = Identity()
    logins = Logins(store, tokens, clients, projects, identity, Cipher(), now, ORIGIN)
    provider = Provider(clients, logins, tokens, verifier, RateLimits(store, now))
    app = create_http_app(
        provider,
        ORIGIN,
        "https://cognito.example",
        lambda: "test-ip-key" * 4,
        lambda: {"keys": []},
        allowed_hosts={urlsplit(ORIGIN).netloc},
        local=True,
    )
    with TestClient(
        app, base_url=ORIGIN, client=("127.0.0.1", 1234), follow_redirects=False
    ) as client:
        yield client, provider, identity


def authorize_parameters(**changes):
    return {
        "client_id": "app",
        "redirect_uri": CALLBACK,
        "response_type": "code",
        "scope": "mcp:access",
        "state": "external-state",
        "resource": RESOURCE,
        "code_challenge_method": "S256",
        "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest())
        .decode()
        .rstrip("="),
        **changes,
    }


def csrf(response):
    match = re.search(r'name="csrf" value="([^"]+)"', response.text)
    assert match, response.text
    return match[1]


def start_nonce(response):
    match = re.search(r'name="start_nonce" value="([^"]+)"', response.text)
    return match[1] if match else ""


def signed_in(client, **changes):
    started = client.get("/oauth/mcp/authorize", params=authorize_parameters(**changes))
    assert started.status_code == 302, started.text
    flow = parse_qs(urlsplit(started.headers["location"]).query)["flow"][0]
    page = client.get(started.headers["location"])
    assert page.status_code == 200, page.text
    login = client.post(
        "/oauth/mcp/consent",
        headers={"Origin": ORIGIN},
        data={
            "flow": flow,
            "csrf": csrf(page),
            "start_nonce": start_nonce(page),
            "action": "login",
        },
    )
    assert login.status_code == 303, login.text
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    callback = client.get("/oauth/mcp/callback", params={"state": state, "code": "upstream-code"})
    assert callback.status_code == 303, callback.text
    page = client.get(callback.headers["location"])
    assert page.status_code == 200, page.text
    return flow, csrf(page)


def code_for(client, mode="current", **fields):
    flow, token = signed_in(client)
    consent = client.post(
        "/oauth/mcp/consent",
        headers={"Origin": ORIGIN},
        data={
            "flow": flow,
            "csrf": token,
            "action": "approve",
            "mode": mode,
            "current_project": "one",
            **fields,
        },
    )
    assert consent.status_code == 303, consent.text
    result = parse_qs(urlsplit(consent.headers["location"]).query)
    assert result["iss"] == [ORIGIN]
    assert result["state"] == ["external-state"]
    return result["code"][0]


def exchange(client, code, **changes):
    return client.post(
        "/oauth/mcp/token",
        data={
            "grant_type": "authorization_code",
            "client_id": "app",
            "code": code,
            "redirect_uri": CALLBACK,
            "code_verifier": VERIFIER,
            "resource": RESOURCE,
            **changes,
        },
    )


def test_expired_used_refresh_is_detected_before_the_sdk_expiry_check(setup, monkeypatch):
    from mcp.server.auth.handlers import token as sdk_token

    from application.mcp_oauth.connections import owner_key
    from application.mcp_oauth.state import Change

    client, provider, _ = setup
    initial = exchange(client, code_for(client)).json()
    now = [int(time.time())]
    monkeypatch.setattr(sdk_token, "time", SimpleNamespace(time=lambda: now[0]))
    provider.tokens.now = lambda: now[0]
    provider.tokens.connections.now = lambda: now[0]
    now[0] += 6 * 86400
    owner = provider.tokens.store.read(owner_key("alice"))
    provider.tokens.store.commit(
        [Change(owner.key, owner.version, owner.value | {"identity_checked_at": now[0]})]
    )
    rotated = client.post(
        "/oauth/mcp/token",
        data={
            "grant_type": "refresh_token",
            "client_id": "app",
            "refresh_token": initial["refresh_token"],
        },
    )
    assert rotated.status_code == 200, rotated.text
    connection_id = jwt.decode(initial["access_token"], options={"verify_signature": False})[
        "connection_id"
    ]
    now[0] += 2 * 86400
    assert provider.tokens.refresh(initial["refresh_token"], "app")[1].expires_at < now[0]
    assert provider.tokens.connections.active(connection_id)
    replay = client.post(
        "/oauth/mcp/token",
        data={
            "grant_type": "refresh_token",
            "client_id": "app",
            "refresh_token": initial["refresh_token"],
        },
    )
    assert replay.status_code == 400
    assert replay.json()["error"] == "invalid_grant"
    assert provider.tokens.connections.active(connection_id) is None


def test_ipv6_privacy_addresses_share_a_64_bit_budget_and_mapped_ipv4_shares_ipv4():
    from starlette.requests import Request

    from knoria_mcp.oauth_http import fingerprint

    def value(address):
        return fingerprint(
            Request({"type": "http", "client": (address, 443), "headers": []}), "secret", True
        )

    assert value("2001:4860:1234:5678::1") == value("2001:4860:1234:5678:ffff::2")
    assert value("2001:4860:1234:5678::1") != value("2001:4860:1234:5679::1")
    assert value("::ffff:8.8.8.8") == value("8.8.8.8")


def test_metadata_outage_returns_503_without_spending_the_invalid_credential_budget(setup):
    from starlette.requests import Request

    from application.mcp_oauth.rate_limits import Limit
    from knoria_mcp.oauth_http import fingerprint

    client, provider, _ = setup

    def unavailable(_):
        raise ValueError("DNS failed")

    provider.clients.cache.hosts = frozenset({"client.example"})
    provider.clients.cache.documents = frozenset({"https://client.example/metadata"})
    provider.clients.fetch = unavailable
    response = client.post(
        "/oauth/mcp/token",
        data={
            "client_id": "https://client.example/metadata",
            "grant_type": "refresh_token",
            "refresh_token": "opaque",
        },
    )
    assert response.status_code == 503
    assert response.json() == {"error": "temporarily_unavailable"}
    assert response.headers["retry-after"] == "5"
    ip = fingerprint(
        Request({"type": "http", "client": ("127.0.0.1", 1), "headers": []}),
        "test-ip-key" * 4,
        True,
    )
    assert provider.tokens.store.read(Limit("token-invalid-ip", ip, 10, 60, 2).key) is None


def test_two_tabs_keep_independent_rotated_cookies_and_both_can_consent(setup):
    client, _, _ = setup
    first, first_csrf = signed_in(client)
    second, second_csrf = signed_in(client)
    assert len([key for key in client.cookies if key.startswith("__Secure-knoria-mcp-")]) == 2
    for flow, token in [(first, first_csrf), (second, second_csrf)]:
        response = client.post(
            "/oauth/mcp/consent",
            headers={"Origin": ORIGIN},
            data={"flow": flow, "csrf": token, "action": "approve", "mode": "all"},
        )
        assert response.status_code == 303
        assert "code=" in response.headers["location"]


@pytest.mark.parametrize("failed_code", [False, True])
def test_upstream_login_failure_returns_only_a_bound_oauth_error_to_the_app(
    setup, monkeypatch, failed_code
):
    from knoria_mcp.oauth_login import BadLogin

    client, _, identity = setup
    started = client.get("/oauth/mcp/authorize", params=authorize_parameters())
    flow = parse_qs(urlsplit(started.headers["location"]).query)["flow"][0]
    page = client.get(started.headers["location"])
    login = client.post(
        "/oauth/mcp/consent",
        headers={"Origin": ORIGIN},
        data={
            "flow": flow,
            "csrf": csrf(page),
            "start_nonce": start_nonce(page),
            "action": "login",
        },
    )
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]

    def fail(*_):
        raise BadLogin

    monkeypatch.setattr(identity, "identity", fail)
    response = client.get(
        "/oauth/mcp/callback",
        params={
            "state": state,
            **(
                {"code": "bad-code"}
                if failed_code
                else {"error": "access_denied", "error_description": "private"}
            ),
        },
    )
    assert response.status_code == 303
    location = response.headers["location"]
    query = parse_qs(urlsplit(location).query)
    assert location.startswith(CALLBACK) and "private" not in location
    assert query["state"] == ["external-state"] and query["iss"] == [ORIGIN]
    assert query["error"] == ["server_error" if failed_code else "access_denied"]
    assert (
        client.get("/oauth/mcp/callback", params={"state": state, "code": "replay"}).status_code
        == 400
    )


def test_back_then_retry_invalidates_only_the_previous_upstream_attempt(setup):
    client, _, _ = setup
    started = client.get("/oauth/mcp/authorize", params=authorize_parameters())
    location = started.headers["location"]
    flow = parse_qs(urlsplit(location).query)["flow"][0]
    states = []
    for _ in range(2):
        page = client.get(location)
        assert page.status_code == 200
        login = client.post(
            "/oauth/mcp/consent",
            headers={"Origin": ORIGIN},
            data={
                "flow": flow,
                "csrf": csrf(page),
                "start_nonce": start_nonce(page),
                "action": "login",
            },
        )
        states.append(parse_qs(urlsplit(login.headers["location"]).query)["state"][0])
    assert states[0] != states[1]
    assert (
        client.get(
            "/oauth/mcp/callback", params={"state": states[0], "code": "upstream-code"}
        ).status_code
        == 400
    )
    assert (
        client.get(
            "/oauth/mcp/callback", params={"state": states[1], "code": "upstream-code"}
        ).status_code
        == 303
    )


def test_used_code_replay_after_sixty_seconds_still_checks_pkce_then_revokes(setup, monkeypatch):
    from mcp.server.auth.handlers import token as sdk_token

    client, provider, _ = setup
    code = code_for(client)
    issued = exchange(client, code).json()
    now = int(time.time()) + 61
    monkeypatch.setattr(sdk_token, "time", SimpleNamespace(time=lambda: now))
    provider.tokens.now = lambda: now
    identifier = jwt.decode(issued["access_token"], options={"verify_signature": False})[
        "connection_id"
    ]
    assert exchange(client, code, code_verifier="x" * 43).status_code == 400
    assert provider.tokens.connections.active(identifier)
    assert exchange(client, code).status_code == 400
    assert provider.tokens.connections.active(identifier) is None


def test_distinct_ipv6_64s_share_a_valid_registration_budget_at_48(setup):
    _, provider, _ = setup
    app = create_http_app(
        provider,
        ORIGIN,
        "https://cognito.example",
        lambda: "secret",
        lambda: {"keys": []},
        allowed_hosts={"knoria.example"},
        local=False,
    )
    body = {
        "client_name": "External app",
        "token_endpoint_auth_method": "none",
        "redirect_uris": ["http://127.0.0.1/callback"],
        "application_type": "native",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
    }
    with TestClient(app, base_url=ORIGIN) as client:
        for index in range(10):
            response = client.post(
                "/oauth/mcp/register",
                json=body,
                headers={"CloudFront-Viewer-Address": f"[2002:0808:0808:{index:x}::1]:443"},
            )
            assert response.status_code == 201, response.text
        blocked = client.post(
            "/oauth/mcp/register",
            json=body,
            headers={"CloudFront-Viewer-Address": "[2002:0808:0808:ffff::1]:443"},
        )
        assert blocked.status_code == 429
        allowed = client.post(
            "/oauth/mcp/register",
            json=body,
            headers={"CloudFront-Viewer-Address": "[2002:0808:0809:ffff::1]:443"},
        )
        assert allowed.status_code == 201


@pytest.mark.parametrize(
    ("mode", "fields", "expected"),
    [("current", {}, ["one"]), ("selected", {"project_ids": "one"}, ["one"]), ("all", {}, None)],
)
def test_login_consent_code_pkce_and_public_client_revoke_work_end_to_end(
    setup, mode, fields, expected
):
    client, provider, _ = setup
    issued = exchange(client, code_for(client, mode, **fields))
    assert issued.status_code == 200, issued.text
    assert issued.headers["cache-control"] == "no-store"
    access = asyncio.run(provider.verifier.verify_token(issued.json()["access_token"]))
    assert access.claims["project_ids"] == expected
    # No client_secret parameter is required for a public client.
    revoked = client.post(
        "/oauth/mcp/revoke",
        data={"client_id": "app", "token": issued.json()["refresh_token"]},
    )
    assert revoked.status_code == 200, revoked.text
    assert asyncio.run(provider.verifier.verify_token(issued.json()["access_token"])) is None


def test_resource_and_pkce_failures_do_not_consume_the_code(setup):
    client, _, _ = setup
    code = code_for(client)
    assert (
        exchange(client, code, resource="https://other.example/mcp").json()["error"]
        == "invalid_target"
    )
    assert exchange(client, code, code_verifier="x" * 43).json()["error"] == "invalid_grant"
    assert exchange(client, code).status_code == 200


def test_metadata_is_knoria_only_and_authorization_errors_include_issuer(setup):
    client, _, _ = setup
    metadata = client.get("/.well-known/oauth-authorization-server").json()
    assert metadata["issuer"] == ORIGIN
    assert metadata["token_endpoint_auth_methods_supported"] == ["none"]
    assert metadata["authorization_response_iss_parameter_supported"]
    assert not metadata["client_id_metadata_document_supported"]
    bad = client.get(
        "/oauth/mcp/authorize", params=authorize_parameters(resource="https://other.example/mcp")
    )
    assert bad.status_code == 400
    assert "location" not in bad.headers


def test_foreign_origin_and_foreign_project_cannot_approve(setup):
    client, provider, _ = setup
    flow, token = signed_in(client)
    body = {
        "flow": flow,
        "csrf": token,
        "action": "approve",
        "mode": "current",
        "current_project": "hidden",
    }
    assert (
        client.post(
            "/oauth/mcp/consent", headers={"Origin": "https://evil.example"}, data=body
        ).status_code
        == 403
    )
    denied = client.post("/oauth/mcp/consent", headers={"Origin": ORIGIN}, data=body)
    assert denied.status_code == 400
    assert provider.tokens.connections.owner("alice")[1].connections == ()


def test_connection_limit_returns_409_without_creating_a_code_or_switching_to_all(setup):
    client, provider, _ = setup
    flow, token = signed_in(client)
    for _ in range(50):
        provider.tokens.connections.reserve("alice", "app", RESOURCE, Scope(mode="all"), CONTEXT)
    result = client.post(
        "/oauth/mcp/consent",
        headers={"Origin": ORIGIN, "Accept": "application/json"},
        data={
            "flow": flow,
            "csrf": token,
            "action": "approve",
            "mode": "current",
            "current_project": "one",
        },
    )
    assert result.status_code == 409
    assert result.json() == {"error": "connection_limit_reached", "limit": 50, "active_count": 50}
    assert provider.logins.flow(flow)[1].stage == "consent"


def test_oversized_or_duplicate_parameters_and_bad_host_are_rejected(setup):
    client, _, _ = setup
    assert (
        client.post(
            "/oauth/mcp/token",
            content="x" * 17000,
            headers={"content-type": "application/x-www-form-urlencoded"},
        ).status_code
        == 413
    )
    assert client.get("/oauth/mcp/authorize?client_id=app&client_id=other").status_code == 400
    assert (
        client.get(
            "/.well-known/oauth-authorization-server", headers={"Host": "evil.example"}
        ).status_code
        == 400
    )


def test_unapproved_cimd_is_standard_authorization_error_without_fetch(setup):
    client, provider, _ = setup
    provider.clients.fetch = lambda _: pytest.fail("Unapproved network access")
    response = client.get(
        "/oauth/mcp/authorize",
        params=authorize_parameters(client_id="https://unreviewed.example/client.json"),
    )
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"
    assert "location" not in response.headers
    assert client.get("/.well-known/oauth-authorization-server").json()["registration_endpoint"]


def test_authorize_cookies_stay_bounded_and_terminal_consent_clears_its_cookie(setup):
    client, provider, _ = setup
    # Remove ingress throttling to test the cookie property even with arbitrary navigation volume.
    provider.limits.charge = lambda *_: None
    for _ in range(120):
        response = client.get("/oauth/mcp/authorize", params=authorize_parameters())
        page = client.get(response.headers["location"])
        assert page.status_code == 200
        assert "set-cookie" not in page.headers
        assert len(list(client.cookies)) <= 8
    assert len(list(client.cookies)) == 8
    flow, token = signed_in(client)
    assert len(list(client.cookies)) == 8
    assert "cookie" not in client.build_request("GET", "/api/projects").headers
    denied = client.post(
        "/oauth/mcp/consent",
        headers={"Origin": ORIGIN},
        data={"flow": flow, "csrf": token, "action": "deny"},
    )
    assert denied.status_code == 303
    from knoria_mcp.oauth_http import cookie_name

    assert cookie_name(flow) not in client.cookies
    assert len(list(client.cookies)) == 7


def test_started_login_cookies_are_bounded_and_newest_flow_can_complete(setup):
    client, provider, _ = setup
    provider.limits.charge = lambda *_: None
    for _ in range(12):
        flow, token = signed_in(client)
        assert len(list(client.cookies)) <= 8
    response = client.post(
        "/oauth/mcp/consent",
        headers={"Origin": ORIGIN},
        data={"flow": flow, "csrf": token, "action": "approve", "mode": "all"},
    )
    assert response.status_code == 303
    assert len(list(client.cookies)) == 7


def test_cimd_connection_uses_pinned_metadata_after_cache_removal_and_host_closure(setup):
    from application.mcp_oauth.state import Change
    from knoria_mcp.oauth_client_cache import cache_key

    from .test_oauth_clients import CLIENT, metadata

    client, provider, _ = setup
    provider.clients.cache.hosts = frozenset({"agent.example"})
    provider.clients.cache.documents = frozenset({CLIENT})
    provider.clients.fetch = lambda _: metadata()
    flow, token = signed_in(client, client_id=CLIENT)
    response = client.post(
        "/oauth/mcp/consent",
        headers={"Origin": ORIGIN},
        data={"flow": flow, "csrf": token, "action": "approve", "mode": "all"},
    )
    code = parse_qs(urlsplit(response.headers["location"]).query)["code"][0]
    store = provider.tokens.store
    snapshot = store.read(cache_key("document", CLIENT))
    assert store.commit([Change(snapshot.key, snapshot.version, None)])
    provider.clients.cache.hosts = frozenset()
    provider.clients.fetch = lambda _: pytest.fail("Existing grants must not fetch metadata")
    issued = exchange(client, code, client_id=CLIENT)
    assert issued.status_code == 200, issued.text
    refreshed = client.post(
        "/oauth/mcp/token",
        data={
            "grant_type": "refresh_token",
            "client_id": CLIENT,
            "resource": RESOURCE,
            "refresh_token": issued.json()["refresh_token"],
        },
    )
    assert refreshed.status_code == 200, refreshed.text
    revoked = client.post(
        "/oauth/mcp/revoke", data={"client_id": CLIENT, "token": refreshed.json()["refresh_token"]}
    )
    assert revoked.status_code == 200
    assert asyncio.run(provider.verifier.verify_token(refreshed.json()["access_token"])) is None


def test_only_valid_token_exchange_renews_dcr_registration(setup):
    from application.mcp_oauth.state import Change
    from knoria_mcp.oauth_clients import REGISTRATION_SECONDS, registration_key

    client, provider, _ = setup
    code = code_for(client)
    store = provider.tokens.store
    old = store.read(registration_key("app"))
    assert store.commit(
        [Change(old.key, old.version, old.value | {"expires_at": provider.tokens.now() - 1})]
    )
    expired = store.read(old.key)
    assert exchange(client, code, code_verifier="x" * 43).status_code == 400
    assert store.read(old.key) == expired
    assert exchange(client, code).status_code == 200
    assert (
        store.read(old.key).value["expires_at"] >= provider.tokens.now() + REGISTRATION_SECONDS - 1
    )


def test_exhausted_dcr_budget_cannot_block_existing_refresh_or_revocation(setup):
    from application.mcp_oauth.rate_limits import Limit
    from application.mcp_oauth.state import Change

    client, provider, _ = setup
    issued = exchange(client, code_for(client)).json()
    store = provider.tokens.store
    key = Limit("register-global", "all", 1000, 86400, 100).key
    budget = store.read(key)
    assert store.commit([Change(key, budget.version, {"at": provider.tokens.now(), "credit": 0})])
    refused = client.post(
        "/oauth/mcp/register",
        json={
            "client_name": "Another external app",
            "application_type": "native",
            "redirect_uris": ["http://127.0.0.1/callback"],
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "scope": "mcp:access",
        },
    )
    assert refused.status_code == 429
    refreshed = client.post(
        "/oauth/mcp/token",
        data={
            "client_id": "app",
            "grant_type": "refresh_token",
            "resource": RESOURCE,
            "refresh_token": issued["refresh_token"],
        },
    )
    assert refreshed.status_code == 200
    assert (
        client.post(
            "/oauth/mcp/revoke",
            data={"client_id": "app", "token": refreshed.json()["refresh_token"]},
        ).status_code
        == 200
    )
    assert asyncio.run(provider.verifier.verify_token(refreshed.json()["access_token"])) is None


@pytest.mark.parametrize("token_kind", ["access", "unknown_long", "malformed_jwt"])
def test_public_revocation_accepts_access_and_unknown_token_values(setup, token_kind):
    client, provider, _ = setup
    issued = exchange(client, code_for(client)).json()
    access = issued["access_token"]
    assert len(access) > 256
    value = (
        access
        if token_kind == "access"
        else "x" * 500
        if token_kind == "unknown_long"
        else "x" * 300 + ".x.x"
    )
    response = client.post("/oauth/mcp/revoke", data={"client_id": "app", "token": value})
    assert response.status_code == 200, response.text
    active = asyncio.run(provider.verifier.verify_token(access))
    assert (active is None) == (token_kind == "access")


def test_oversized_refresh_returns_standard_json_error(setup):
    client, _, _ = setup
    response = client.post(
        "/oauth/mcp/token",
        data={
            "client_id": "app",
            "grant_type": "refresh_token",
            "resource": RESOURCE,
            "refresh_token": "x" * 500,
        },
    )
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_grant"


def test_long_cimd_client_identifier_can_exchange_and_revoke_with_pinned_metadata(setup):
    from application.mcp_oauth.state import Change
    from knoria_mcp.oauth_client_cache import cache_key

    from .test_oauth_clients import metadata

    client, provider, _ = setup
    identifier = "https://agent.example/" + "a" * 300 + "/client.json"
    provider.clients.cache.hosts = frozenset({"agent.example"})
    provider.clients.cache.documents = frozenset({identifier})
    provider.clients.fetch = lambda _: metadata(client_id=identifier)
    flow, csrf_token = signed_in(client, client_id=identifier)
    consent = client.post(
        "/oauth/mcp/consent",
        headers={"Origin": ORIGIN},
        data={"flow": flow, "csrf": csrf_token, "action": "approve", "mode": "all"},
    )
    code = parse_qs(urlsplit(consent.headers["location"]).query)["code"][0]
    document = provider.tokens.store.read(cache_key("document", identifier))
    provider.tokens.store.commit([Change(document.key, document.version, None)])
    provider.clients.cache.documents = frozenset()
    issued = exchange(client, code, client_id=identifier)
    assert issued.status_code == 200, issued.text
    response = client.post(
        "/oauth/mcp/revoke", data={"client_id": identifier, "token": issued.json()["access_token"]}
    )
    assert response.status_code == 200
    assert asyncio.run(provider.verifier.verify_token(issued.json()["access_token"])) is None


def test_reserved_name_error_explains_how_to_choose_a_server_alias(setup):
    client, _, _ = setup
    response = client.post(
        "/oauth/mcp/register",
        json={
            "client_name": "Claude Code (knoria)",
            "application_type": "native",
            "redirect_uris": [CALLBACK],
            "token_endpoint_auth_method": "none",
        },
    )
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_client_metadata"
    assert "another server alias" in response.json()["error_description"]


def test_deleted_dcr_registration_does_not_destroy_an_existing_grant(setup):
    from application.mcp_oauth.state import Change
    from knoria_mcp.oauth_clients import registration_key

    client, provider, _ = setup
    issued = exchange(client, code_for(client)).json()
    saved = provider.tokens.store.read(registration_key("app"))
    assert provider.tokens.store.commit([Change(saved.key, saved.version, None)])
    refreshed = client.post(
        "/oauth/mcp/token",
        data={
            "client_id": "app",
            "grant_type": "refresh_token",
            "resource": RESOURCE,
            "refresh_token": issued["refresh_token"],
        },
    )
    assert refreshed.status_code == 200
    assert provider.tokens.store.read(saved.key) is None  # No anonymous registry recreation.
    assert (
        client.post(
            "/oauth/mcp/revoke",
            data={"client_id": "app", "token": refreshed.json()["access_token"]},
        ).status_code
        == 200
    )
    assert asyncio.run(provider.verifier.verify_token(refreshed.json()["access_token"])) is None


@pytest.mark.parametrize("action", ["login", "deny"])
def test_leaked_consent_url_cannot_be_claimed_by_another_browser(setup, action):
    client, provider, identity = setup
    started = client.get("/oauth/mcp/authorize", params=authorize_parameters())
    location = started.headers["location"]
    flow = parse_qs(urlsplit(location).query)["flow"][0]
    original = client.get(location)
    with TestClient(
        client.app, base_url=ORIGIN, client=("127.0.0.2", 1235), follow_redirects=False
    ) as attacker:
        copied = attacker.get(location)
        assert copied.status_code == 200
        denied = attacker.post(
            "/oauth/mcp/consent",
            headers={"Origin": ORIGIN},
            data={
                "flow": flow,
                "csrf": csrf(copied),
                "start_nonce": start_nonce(copied),
                "action": action,
            },
        )
        assert denied.status_code == 400 and "location" not in denied.headers
        from knoria_mcp.oauth_http import cookie_name

        attacker.cookies.set(
            cookie_name(flow), "1000.forged", domain="knoria.example", path="/oauth/mcp"
        )
        forged = attacker.post(
            "/oauth/mcp/consent",
            headers={"Origin": ORIGIN},
            data={
                "flow": flow,
                "csrf": csrf(copied),
                "start_nonce": start_nonce(copied),
                "action": action,
            },
        )
        assert forged.status_code == 400
        assert identity.parameters is None
        assert provider.logins.flow(flow)[1].stage == "start"
    login = client.post(
        "/oauth/mcp/consent",
        headers={"Origin": ORIGIN},
        data={
            "flow": flow,
            "csrf": csrf(original),
            "start_nonce": start_nonce(original),
            "action": "login",
        },
    )
    assert login.status_code == 303
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    callback = client.get("/oauth/mcp/callback", params={"state": state, "code": "upstream-code"})
    page = client.get(callback.headers["location"])
    approved = client.post(
        "/oauth/mcp/consent",
        headers={"Origin": ORIGIN},
        data={
            "flow": flow,
            "csrf": csrf(page),
            "action": "approve",
            "mode": "all",
        },
    )
    code = parse_qs(urlsplit(approved.headers["location"]).query)["code"][0]
    issued = exchange(client, code)
    assert issued.status_code == 200
    verified = asyncio.run(provider.verifier.verify_token(issued.json()["access_token"]))
    assert verified.subject == "alice"


def test_authorization_browser_binding_is_not_returned_in_the_form(setup):
    from knoria_mcp.oauth_http import cookie_name

    client, provider, _ = setup
    response = client.get("/oauth/mcp/authorize", params=authorize_parameters())
    flow = parse_qs(urlsplit(response.headers["location"]).query)["flow"][0]
    binding = client.cookies.get(cookie_name(flow)).split(".", 1)[1]
    page = client.get(response.headers["location"])
    assert binding not in page.text and start_nonce(page) != binding
    from knoria_mcp.oauth_login import BadLogin

    with pytest.raises(BadLogin):
        provider.logins.bind_browser(flow)


def test_parallel_authorize_responses_cannot_create_more_than_eight_cookie_names(setup):
    client, provider, _ = setup
    provider.limits.charge = lambda *_: None
    names = set()
    # Concurrent navigations may all carry the same cookie snapshot. Applying their
    # responses in any order is bounded because the server has only eight slot names.
    for _ in range(30):
        response = client.get(
            "/oauth/mcp/authorize", params=authorize_parameters(), headers={"Cookie": ""}
        )
        assert response.status_code == 302
        names.update(response.cookies.keys())
    assert len(names) <= 8
    assert all(name in {f"__Secure-knoria-mcp-{i}" for i in range(8)} for name in names)
    assert len(client.cookies) <= 8


def test_the_language_chosen_on_the_page_carries_to_cognito_and_the_scope_step(setup):
    client, _, _ = setup
    started = client.get("/oauth/mcp/authorize", params=authorize_parameters(ui_locales="en"))
    flow = parse_qs(urlsplit(started.headers["location"]).query)["flow"][0]
    english = client.get(started.headers["location"])
    assert '<html lang="en">' in english.text
    assert 'hreflang="ja"' in english.text and 'aria-current="true">English' in english.text
    page = client.get("/oauth/mcp/consent", params={"flow": flow, "lang": "ja"})
    assert '<html lang="ja">' in page.text and 'name="lang" value="ja"' in page.text
    assert "このアプリを接続するためにログイン" in page.text
    # A language the pages do not have falls back to the flow's.
    assert (
        '<html lang="en">'
        in client.get("/oauth/mcp/consent", params={"flow": flow, "lang": "fr"}).text
    )
    login = client.post(
        "/oauth/mcp/consent",
        headers={"Origin": ORIGIN},
        data={
            "flow": flow,
            "csrf": csrf(page),
            "start_nonce": start_nonce(page),
            "action": "login",
            "lang": "ja",
        },
    )
    upstream = parse_qs(urlsplit(login.headers["location"]).query)
    assert upstream["lang"] == ["ja"]
    callback = client.get(
        "/oauth/mcp/callback", params={"state": upstream["state"][0], "code": "upstream-code"}
    )
    scope = client.get(callback.headers["location"])
    assert '<html lang="ja">' in scope.text and "許可して接続" in scope.text


def test_a_language_chosen_on_the_page_is_remembered_for_the_next_connection(setup):
    client, _, _ = setup
    started = client.get("/oauth/mcp/authorize", params=authorize_parameters())
    flow = parse_qs(urlsplit(started.headers["location"]).query)["flow"][0]
    chosen = client.get("/oauth/mcp/consent", params={"flow": flow, "lang": "ja"})
    cookie = chosen.headers["set-cookie"]
    assert cookie.startswith("__Host-knoria-language=ja;") and "Max-Age=31536000" in cookie
    assert "Path=/" in cookie and "Secure" in cookie and "SameSite=lax" in cookie
    # A page opened without a choice writes nothing.
    assert "set-cookie" not in client.get(started.headers["location"]).headers
    # The next connection opens in it, before the app's hint and the browser's language.
    client.cookies.set("__Host-knoria-language", "ja")
    again = client.get(
        "/oauth/mcp/authorize",
        params=authorize_parameters(ui_locales="en"),
        headers={"Accept-Language": "ko-KR"},
    )
    assert '<html lang="ja">' in client.get(again.headers["location"]).text


def test_without_a_choice_the_browser_language_decides_and_other_languages_are_english(setup):
    client, _, _ = setup
    for header, shown in (("ko-KR,ko;q=0.9", "ko"), ("ja", "ja"), ("fr-FR", "en"), ("", "en")):
        client.cookies.clear()
        started = client.get(
            "/oauth/mcp/authorize",
            params=authorize_parameters(),
            headers={"Accept-Language": header} if header else {},
        )
        assert f'<html lang="{shown}">' in client.get(started.headers["location"]).text, header
