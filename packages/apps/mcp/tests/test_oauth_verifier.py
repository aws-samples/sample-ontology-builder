import base64
import hashlib
import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from application.mcp_oauth.connections import AuditContext, Scope
from application.mcp_oauth.state import Change, Key, MemoryStateStore
from application.mcp_oauth.tokens import Tokens
from knoria_mcp.oauth_verifier import KnoriaTokenVerifier

ISSUER = "https://knoria.example"
RESOURCE = f"{ISSUER}/api/mcp"
CONTEXT = AuditContext(actor_type="user", actor_id="alice", request_id="verification")
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def setup():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    store = MemoryStateStore()

    class Signer:
        def sign(self, claims):
            return jwt.encode(
                claims, private, algorithm="RS256", headers={"kid": "known", "typ": "at+jwt"}
            )

    def now():
        return int(time.time())

    tokens = Tokens(store, Signer(), now, ISSUER, RESOURCE)
    verifier = KnoriaTokenVerifier(
        ISSUER,
        RESOURCE,
        {"known"},
        tokens.connections,
        keys=SimpleNamespace(
            get_signing_key_from_jwt=lambda _: SimpleNamespace(key=private.public_key())
        ),
        now=now,
    )
    challenge = base64.urlsafe_b64encode(hashlib.sha256(b"v" * 43).digest()).decode().rstrip("=")
    code = tokens.approve(
        "alice",
        "app",
        "http://127.0.0.1/callback",
        challenge,
        Scope(mode="selected", project_ids=("one",)),
        CONTEXT,
        consent_changes=[Change(Key("CONSENT#one"), None, {"used": True})],
    )
    issued = tokens.exchange_code(code, "app", RESOURCE, CONTEXT)
    return tokens, verifier, issued, private


async def test_revocation_refuses_the_same_signed_token_on_the_next_request(setup):
    tokens, verifier, issued, _ = setup
    access = await verifier.verify_token(issued.access_token)
    assert access.subject == "alice" and access.claims["project_ids"] == ["one"]
    tokens.connections.revoke("alice", access.claims["connection_id"], CONTEXT)
    assert await verifier.verify_token(issued.access_token) is None


async def test_pinned_kms_key_is_cached_without_calling_the_authority_jwks(setup, monkeypatch):
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    from adapters.mcp_oauth_keys import KmsPublicKey
    from knoria_mcp.oauth_public_keys import PublicKeys

    _, verifier, issued, private = setup
    arn = "arn:aws:kms:ap-northeast-2:123456789012:key/known"
    reads = []

    def read(self):
        reads.append(self.key_arn)
        return private.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)

    monkeypatch.setattr(
        KmsPublicKey, "__init__", lambda self, key_arn: setattr(self, "key_arn", key_arn)
    )
    monkeypatch.setattr(KmsPublicKey, "read", read)
    verifier.keys = PublicKeys({"known": arn})
    assert await verifier.verify_token(issued.access_token)

    def unavailable(_):
        raise RuntimeError("KMS or authority unavailable")

    monkeypatch.setattr(KmsPublicKey, "read", unavailable)
    assert await verifier.verify_token(issued.access_token)
    assert reads == [arn]


async def test_a_cold_kms_key_failure_propagates_as_unavailable(setup, monkeypatch):
    from adapters.mcp_oauth_keys import KmsPublicKey
    from knoria_mcp.oauth_public_keys import KeyUnavailable, PublicKeys

    _, verifier, issued, _ = setup

    def unavailable(*_):
        raise RuntimeError("KMS unavailable")

    monkeypatch.setattr(KmsPublicKey, "__init__", unavailable)
    verifier.keys = PublicKeys({"known": "configured-arn"})
    with pytest.raises(KeyUnavailable):
        await verifier.verify_token(issued.access_token)


@pytest.mark.parametrize(
    "updates",
    [
        {"iss": "https://cognito-idp.example/pool"},
        {"aud": [RESOURCE]},
        {"sub": "bob"},
        {"client_id": "other-app"},
        {"connection_id": "unknown"},
        {"scope": "mcp:access admin"},
        {"connection_version": True},
        {"owner_epoch": 20},
        {"project_ids": ["secret"]},
    ],
)
async def test_even_a_valid_signature_does_not_override_connection_binding(setup, updates):
    _, verifier, issued, private = setup
    claims = jwt.decode(issued.access_token, options={"verify_signature": False})
    changed = jwt.encode(
        claims | updates, private, algorithm="RS256", headers={"kid": "known", "typ": "at+jwt"}
    )
    assert await verifier.verify_token(changed) is None


async def test_unknown_key_and_id_token_are_rejected_before_key_lookup(setup):
    _, verifier, issued, private = setup
    claims = jwt.decode(issued.access_token, options={"verify_signature": False})
    verifier.keys = None  # Lookup would fail if attempted.
    for headers in [{"kid": "unknown", "typ": "at+jwt"}, {"kid": "known", "typ": "JWT"}]:
        token = jwt.encode(claims, private, algorithm="RS256", headers=headers)
        assert await verifier.verify_token(token) is None


async def test_store_outage_is_not_reinterpreted_as_an_unrestricted_connection(setup):
    _, verifier, issued, _ = setup

    def unavailable(_):
        raise RuntimeError("store unavailable")

    verifier.connections.active = unavailable
    with pytest.raises(RuntimeError):
        await verifier.verify_token(issued.access_token)


async def test_a_retired_key_is_denied_even_if_an_older_app_configuration_still_trusts_it(setup):
    from application.mcp_oauth.key_policy import POLICY_KEY

    tokens, verifier, issued, _ = setup
    assert await verifier.verify_token(issued.access_token)
    assert tokens.store.commit([Change(POLICY_KEY, None, {"retired_kids": ["known"]})])
    assert "known" in verifier.kids
    assert await verifier.verify_token(issued.access_token) is None
