import base64
import hashlib
import json
import time
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from mcp.server.auth.provider import AuthorizationParams
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyUrl

from application.mcp_oauth.connections import AuditContext, Scope
from application.mcp_oauth.state import MemoryStateStore
from application.mcp_oauth.tokens import Tokens
from application.projects.repository import InMemoryProjectRepository, Project
from application.refusals import Refused
from knoria_mcp.oauth_clients import Clients
from knoria_mcp.oauth_login import BadLogin, LoginIdentity, Logins

ORIGIN = "https://knoria.example"
RESOURCE = f"{ORIGIN}/api/mcp"
CONTEXT = AuditContext(actor_type="anonymous", request_id="login-test")


class Cipher:
    def encrypt(self, value, transaction_id):
        return json.dumps({"context": transaction_id, "value": value})

    def decrypt(self, value, transaction_id):
        decoded = json.loads(value)
        assert decoded["context"] == transaction_id
        return decoded["value"]


class Identity:
    def __init__(self, now=lambda: int(time.time())):
        self.now = now
        self.parameters = None
        self.calls = 0

    def authorize_url(self, state, nonce, challenge, language="en"):
        self.parameters = {"state": state, "nonce": nonce, "challenge": challenge, "lang": language}
        return "https://cognito.example/authorize?" + urlencode(self.parameters)

    def identity(self, code, verifier, nonce):
        self.calls += 1
        assert code == "upstream-code"
        assert nonce == self.parameters["nonce"]
        assert (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
            == self.parameters["challenge"]
        )
        return LoginIdentity(subject="alice", username="Alice", auth_time=self.now())


class Signer:
    def sign(self, claims):
        return json.dumps(claims)


@pytest.fixture
def setup():
    now = [1000]
    store = MemoryStateStore()
    clients = Clients(store, lambda: now[0], ORIGIN, lambda _: {})
    info = OAuthClientInformationFull(
        client_id="registered-app",
        client_name="An app",
        redirect_uris=[AnyUrl("http://127.0.0.1/callback")],
        token_endpoint_auth_method="none",
        application_type="native",
        scope="mcp:access",
    )
    clients.register(info, CONTEXT)
    client = clients.get(info.client_id)
    projects = InMemoryProjectRepository()
    for id, owner in [("one", "alice"), ("hidden", "bob")]:
        projects.create(Project(id, id, "", datetime.now(UTC), datetime.now(UTC)), owner)
    tokens = Tokens(store, Signer(), lambda: now[0], ORIGIN, RESOURCE)
    identity = Identity(lambda: now[0])
    logins = Logins(store, tokens, clients, projects, identity, Cipher(), lambda: now[0], ORIGIN)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(b"v" * 43).digest()).decode().rstrip("=")
    url = logins.create(
        client,
        AuthorizationParams(
            state="external-state",
            scopes=["mcp:access"],
            code_challenge=challenge,
            redirect_uri=AnyUrl("http://127.0.0.1:59123/callback"),
            redirect_uri_provided_explicitly=True,
            resource=RESOURCE,
        ),
    )
    flow = parse_qs(urlsplit(url).query)["flow"][0]
    identity.browser_cookie = logins.bind_browser(flow)
    return logins, identity, flow, now


def reach_consent(logins, identity, flow):
    _, cookie, csrf = logins.view(flow, None)
    url, cookie = logins.begin(flow, identity.browser_cookie, csrf, CONTEXT, start_nonce=cookie)
    state = parse_qs(urlsplit(url).query)["state"][0]
    _, rotated = logins.callback(state, "upstream-code", cookie, CONTEXT)
    assert rotated != cookie
    assert state != "external-state"
    _, rotated, csrf = logins.view(flow, rotated)
    return rotated, csrf


def test_login_alone_grants_no_project_access_and_consent_is_one_use(setup):
    logins, identity, flow, _ = setup
    cookie, csrf = reach_consent(logins, identity, flow)
    assert logins.tokens.connections.owner("alice")[1].connections == ()
    redirect = logins.consent(
        flow, cookie, csrf, Scope(mode="selected", project_ids=("one",)), CONTEXT
    )
    result = parse_qs(urlsplit(redirect).query)
    assert result["state"] == ["external-state"]
    assert result["iss"] == [ORIGIN]
    code = result["code"][0]
    assert code != "upstream-code"
    issued = logins.tokens.exchange_code(code, "registered-app", RESOURCE, CONTEXT)
    connection = logins.tokens.connections.active(json.loads(issued.access_token)["connection_id"])
    assert connection.scope.project_ids == ("one",)
    with pytest.raises(BadLogin):
        logins.consent(flow, cookie, csrf, Scope(mode="all"), CONTEXT)


def test_no_cookie_or_csrf_can_be_substituted_during_login(setup):
    logins, identity, flow, _ = setup
    _, cookie, csrf = logins.view(flow, None)
    with pytest.raises(BadLogin):
        logins.begin(flow, identity.browser_cookie, "wrong-csrf", CONTEXT, start_nonce=cookie)
    with pytest.raises(BadLogin):
        logins.view(flow, "another-browser")
    redirect, cookie = logins.begin(
        flow, identity.browser_cookie, csrf, CONTEXT, start_nonce=cookie
    )
    state = parse_qs(urlsplit(redirect).query)["state"][0]
    with pytest.raises(BadLogin):
        logins.callback(state, "upstream-code", "another-browser", CONTEXT)
    assert identity.calls == 0
    _, new_cookie = logins.callback(state, "upstream-code", cookie, CONTEXT)
    with pytest.raises(BadLogin):
        logins.callback(state, "upstream-code", new_cookie, CONTEXT)
    assert identity.calls == 1


def test_project_permissions_are_checked_at_consent_and_foreign_scope_is_refused(setup):
    logins, identity, flow, _ = setup
    cookie, csrf = reach_consent(logins, identity, flow)
    with pytest.raises(Refused):
        logins.consent(flow, cookie, csrf, Scope(mode="selected", project_ids=("hidden",)), CONTEXT)
    assert logins.tokens.connections.owner("alice")[1].connections == ()
    assert logins.flow(flow)[1].stage == "consent"


def test_cancel_returns_only_access_denied_with_external_state_and_issuer(setup):
    logins, identity, flow, _ = setup
    _, cookie, csrf = logins.view(flow, None)
    returned = parse_qs(
        urlsplit(
            logins.deny(flow, identity.browser_cookie, csrf, CONTEXT, start_nonce=cookie)
        ).query
    )
    assert returned == {"error": ["access_denied"], "iss": [ORIGIN], "state": ["external-state"]}
    with pytest.raises(BadLogin):
        logins.view(flow, cookie)


def test_an_expired_flow_does_not_turn_into_a_fresh_login(setup):
    logins, _, flow, now = setup
    now[0] += 600
    with pytest.raises(BadLogin):
        logins.view(flow, None)


def test_prelogin_form_cannot_approve_project_access(setup):
    logins, _, flow, _ = setup
    _, cookie, csrf = logins.view(flow, None)
    with pytest.raises(BadLogin):
        logins.consent(flow, cookie, csrf, Scope(mode="all"), CONTEXT)


def test_stale_upstream_login_cannot_satisfy_explicit_reauthentication(setup):
    logins, identity, flow, now = setup
    _, cookie, csrf = logins.view(flow, None)
    url, rotated = logins.begin(flow, identity.browser_cookie, csrf, CONTEXT, start_nonce=cookie)
    assert rotated != cookie
    identity.now = lambda: now[0] - 120
    state = parse_qs(urlsplit(url).query)["state"][0]
    with pytest.raises(BadLogin):
        logins.callback(state, "upstream-code", rotated, CONTEXT)
    assert logins.tokens.connections.owner("alice")[1].connections == ()


def test_passive_preview_does_not_invalidate_an_existing_start_form(setup):
    logins, identity, flow, _ = setup
    _, cookie, csrf = logins.view(flow, None)
    for _ in range(3):
        logins.view(flow, None)
    url, private_cookie = logins.begin(
        flow, identity.browser_cookie, csrf, CONTEXT, start_nonce=cookie
    )
    state = parse_qs(urlsplit(url).query)["state"][0]
    assert logins.callback(state, "upstream-code", private_cookie, CONTEXT)
    with pytest.raises(BadLogin):
        logins.begin(flow, identity.browser_cookie, csrf, CONTEXT, start_nonce=cookie)
