import base64
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from application.mcp_oauth.connections import AuditContext, Scope
from application.mcp_oauth.state import Change, Key, MemoryStateStore
from application.mcp_oauth.tokens import InvalidGrant, Tokens

RESOURCE = "https://knoria.example/api/mcp"
CONTEXT = AuditContext(actor_type="client", actor_id="app", request_id="token-test")
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(b"v" * 43).digest()).decode().rstrip("=")


class Signer:
    def __init__(self):
        self.fail = False

    def sign(self, claims):
        if self.fail:
            raise RuntimeError("KMS unavailable")
        return json.dumps(claims)


@pytest.fixture
def setup():
    now = [1000]
    store, signer = MemoryStateStore(), Signer()
    tokens = Tokens(store, signer, lambda: now[0], "https://knoria.example", RESOURCE)
    return tokens, store, signer, now


def approve(tokens, store, identifier="test"):
    consent = Change(Key(f"CONSENT#{identifier}"), None, {"consumed": True})
    return tokens.approve(
        "alice",
        "app",
        "http://127.0.0.1:8765/callback",
        CHALLENGE,
        Scope(mode="selected", project_ids=("one",)),
        CONTEXT,
        consent_changes=[consent],
    )


def test_a_signed_access_token_and_opaque_refresh_keep_connection_binding(setup):
    tokens, store, _, _ = setup
    raw = approve(tokens, store)
    issued = tokens.exchange_code(raw, "app", RESOURCE, CONTEXT)
    claims = json.loads(issued.access_token)
    assert claims["aud"] == RESOURCE and claims["sub"] == "alice"
    assert claims["scope"] == "mcp:access" and claims["client_id"] == "app"
    assert claims["exp"] - claims["iat"] == issued.expires_in == 600
    connection = tokens.connections.active(claims["connection_id"])
    assert connection.scope.project_ids == ("one",)
    assert tokens.refresh(issued.refresh_token, "app")[1].connection_id == connection.id
    assert tokens.code(raw, "app")[1].used


def test_wrong_client_or_resource_does_not_consume_or_revoke_credentials(setup):
    tokens, store, _, _ = setup
    raw = approve(tokens, store)
    with pytest.raises(InvalidGrant):
        tokens.exchange_code(raw, "other-app", RESOURCE, CONTEXT)
    with pytest.raises(InvalidGrant):
        tokens.exchange_code(raw, "app", "https://other.example/api/mcp", CONTEXT)
    issued = tokens.exchange_code(raw, "app", RESOURCE, CONTEXT)
    with pytest.raises(InvalidGrant):
        tokens.exchange_refresh(issued.refresh_token, "other-app", RESOURCE, CONTEXT)
    assert tokens.connections.active(json.loads(issued.access_token)["connection_id"])


def test_replaying_a_used_refresh_revokes_the_connection_and_new_refresh(setup):
    tokens, store, _, now = setup
    issued = tokens.exchange_code(approve(tokens, store), "app", RESOURCE, CONTEXT)
    now[0] += 30
    rotated = tokens.exchange_refresh(issued.refresh_token, "app", RESOURCE, CONTEXT)
    assert rotated.refresh_token != issued.refresh_token
    with pytest.raises(InvalidGrant):
        tokens.exchange_refresh(issued.refresh_token, "app", RESOURCE, CONTEXT)
    assert tokens.connections.active(json.loads(rotated.access_token)["connection_id"]) is None
    with pytest.raises(InvalidGrant):
        tokens.exchange_refresh(rotated.refresh_token, "app", RESOURCE, CONTEXT)


def test_expired_refresh_replay_checks_binding_before_revoking_a_live_connection(setup):
    from application.mcp_oauth.connections import owner_key

    tokens, store, _, now = setup
    issued = tokens.exchange_code(approve(tokens, store), "app", RESOURCE, CONTEXT)
    now[0] += 6 * 86400
    owner = store.read(owner_key("alice"))
    store.commit([Change(owner.key, owner.version, owner.value | {"identity_checked_at": now[0]})])
    rotated = tokens.exchange_refresh(issued.refresh_token, "app", RESOURCE, CONTEXT)
    now[0] += 2 * 86400
    connection_id = json.loads(rotated.access_token)["connection_id"]
    assert tokens.connections.active(connection_id)
    for client, resource in [("other", RESOURCE), ("app", RESOURCE + "/other")]:
        with pytest.raises(InvalidGrant):
            tokens.exchange_refresh(issued.refresh_token, client, resource, CONTEXT)
        assert tokens.connections.active(connection_id)
    with pytest.raises(InvalidGrant):
        tokens.exchange_refresh(issued.refresh_token, "app", RESOURCE, CONTEXT)
    assert tokens.connections.active(connection_id) is None


def test_replaying_a_bound_authorization_code_revokes_its_connection(setup):
    tokens, store, _, _ = setup
    raw = approve(tokens, store)
    issued = tokens.exchange_code(raw, "app", RESOURCE, CONTEXT)
    with pytest.raises(InvalidGrant):
        tokens.exchange_code(raw, "app", RESOURCE, CONTEXT)
    assert tokens.connections.active(json.loads(issued.access_token)["connection_id"]) is None


def test_kms_failure_does_not_consume_a_credential(setup):
    tokens, store, signer, _ = setup
    raw = approve(tokens, store)
    signer.fail = True
    with pytest.raises(RuntimeError):
        tokens.exchange_code(raw, "app", RESOURCE, CONTEXT)
    assert not tokens.code(raw, "app")[1].used
    signer.fail = False
    assert tokens.exchange_code(raw, "app", RESOURCE, CONTEXT)


def test_parallel_refresh_never_issues_two_successful_responses(setup):
    tokens, store, _, _ = setup
    issued = tokens.exchange_code(approve(tokens, store), "app", RESOURCE, CONTEXT)

    def refresh(_):
        try:
            return tokens.exchange_refresh(issued.refresh_token, "app", RESOURCE, CONTEXT)
        except InvalidGrant:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(refresh, range(2)))
    assert sum(result is not None for result in outcomes) == 1
    assert tokens.connections.active(json.loads(issued.access_token)["connection_id"]) is None


def test_refresh_does_not_extend_absolute_connection_lifetime(setup):
    tokens, store, _, now = setup
    issued = tokens.exchange_code(approve(tokens, store), "app", RESOURCE, CONTEXT)
    absolute = 1000 + 30 * 86400
    for day in range(6, 30, 6):
        now[0] = 1000 + day * 86400
        tokens.connections.enable("alice", CONTEXT)
        issued = tokens.exchange_refresh(issued.refresh_token, "app", RESOURCE, CONTEXT)
    now[0] = absolute - 1
    tokens.connections.enable("alice", CONTEXT)
    issued = tokens.exchange_refresh(issued.refresh_token, "app", RESOURCE, CONTEXT)
    assert issued.expires_in == 1
    now[0] = absolute
    with pytest.raises(InvalidGrant):
        tokens.exchange_refresh(issued.refresh_token, "app", RESOURCE, CONTEXT)


def test_owner_disable_blocks_refresh_even_when_signed_access_is_unexpired(setup):
    tokens, store, _, _ = setup
    issued = tokens.exchange_code(approve(tokens, store), "app", RESOURCE, CONTEXT)
    tokens.connections.revoke_all("alice", CONTEXT, disable=True)
    with pytest.raises(InvalidGrant):
        tokens.exchange_refresh(issued.refresh_token, "app", RESOURCE, CONTEXT)


def test_access_only_bridge_issues_no_refresh_and_frees_its_slot_when_access_expires(setup):
    tokens, store, _, now = setup
    issued = tokens.exchange_code(
        approve(tokens, store), "app", RESOURCE, CONTEXT, allow_refresh=False
    )
    assert issued.refresh_token is None
    assert tokens.connections.listed("alice", CONTEXT)[0].expires_at == now[0] + 600
    now[0] += 600
    assert tokens.connections.listed("alice", CONTEXT) == []


def test_stale_identity_status_does_not_consume_the_refresh_token(setup):
    from application.mcp_oauth.connections import IdentityStatusStale

    tokens, store, _, now = setup
    issued = tokens.exchange_code(approve(tokens, store), "app", RESOURCE, CONTEXT)
    now[0] += 301
    with pytest.raises(IdentityStatusStale):
        tokens.exchange_refresh(issued.refresh_token, "app", RESOURCE, CONTEXT)
    assert not tokens.refresh(issued.refresh_token, "app")[1].used
    tokens.connections.enable("alice", CONTEXT)
    assert tokens.exchange_refresh(issued.refresh_token, "app", RESOURCE, CONTEXT).refresh_token
