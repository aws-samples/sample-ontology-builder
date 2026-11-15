import time
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from knoria_mcp.oauth_identity import CognitoIdentity
from knoria_mcp.oauth_login import BadLogin


def identity(patch=None, status=200):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = int(time.time())
    claims = {
        "iss": "https://cognito.example/pool",
        "aud": "shared-login",
        "sub": "alice",
        "cognito:username": "Alice",
        "token_use": "id",
        "iat": now,
        "auth_time": now,
        "exp": now + 600,
        "nonce": "expected",
    } | (patch or {})
    signed = jwt.encode(claims, key, algorithm="RS256", headers={"kid": "key"})
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return httpx.Response(
            status,
            json={
                "id_token": signed,
                "access_token": "private-upstream-access",
                "refresh_token": "private-upstream-refresh",
            },
        )

    service = CognitoIdentity(
        "https://cognito.example/pool",
        "https://login.example",
        "shared-login",
        lambda: "synthetic-secret",
        "https://knoria.example/oauth/mcp/callback",
        keys=SimpleNamespace(
            get_signing_key_from_jwt=lambda _: SimpleNamespace(key=key.public_key())
        ),
        post=post,
    )
    return service, calls


def test_identity_exchange_returns_only_verified_identity_and_uses_the_upstream_pkce():
    service, calls = identity()
    person = service.identity("code", "verifier", "expected")
    assert person.subject == "alice" and person.username == "Alice"
    assert "private-upstream" not in person.model_dump_json()
    assert calls[0][0] == "https://login.example/oauth2/token"
    assert calls[0][1]["data"]["code_verifier"] == "verifier"
    assert calls[0][1]["data"]["redirect_uri"].endswith("/oauth/mcp/callback")
    assert calls[0][1]["follow_redirects"] is False


@pytest.mark.parametrize(
    "patch",
    [
        {"nonce": "another-flow"},
        {"aud": "another-client"},
        {"iss": "https://another.example"},
        {"token_use": "access"},
        {"exp": 1},
        {"sub": ""},
        {"nonce": 123},
        {"auth_time": None},
        {"auth_time": True},
        {"auth_time": "123"},
        # Computed when the test runs: a value taken at collection is past by then in a long run.
        lambda: {"auth_time": int(time.time()) + 1000},
    ],
)
def test_unrelated_or_expired_upstream_identity_is_rejected(patch):
    service, _ = identity(patch() if callable(patch) else patch)
    with pytest.raises(BadLogin):
        service.identity("code", "verifier", "expected")


def test_upstream_failure_is_not_returned_as_identity():
    service, _ = identity(status=400)
    with pytest.raises(BadLogin):
        service.identity("code", "verifier", "expected")


def test_login_is_explicit_and_captures_the_upstream_account_revision():
    from urllib.parse import parse_qs, urlsplit

    from application.mcp_oauth.connections import AccountStatus

    service, _ = identity()
    parameters = parse_qs(urlsplit(service.authorize_url("state", "nonce", "challenge")).query)
    assert parameters["prompt"] == ["login"]
    assert parameters["lang"] == ["en"]
    chosen = service.authorize_url("state", "nonce", "challenge", language="ja")
    assert parse_qs(urlsplit(chosen).query)["lang"] == ["ja"]
    service.status = lambda _: AccountStatus(
        subject="alice",
        username="canonical-alice",
        enabled=True,
        revision=123456,
    )
    result = service.identity("code", "verifier", "expected")
    assert result.username == "canonical-alice" and result.revision == 123456
    service.status = lambda _: AccountStatus(
        subject="alice",
        username="canonical-alice",
        enabled=False,
        revision=123457,
    )
    with pytest.raises(BadLogin):
        service.identity("code", "verifier", "expected")
