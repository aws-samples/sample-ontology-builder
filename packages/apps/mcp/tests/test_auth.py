import asyncio
import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from knoria_mcp.auth import AuthConfig, CognitoTokenVerifier


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(config, key, **changes):
    claims = {
        "iss": config.issuer,
        "aud": config.resource_url,
        "sub": "alice",
        "client_id": config.client_id,
        "scope": config.scope,
        "token_use": "access",
        "exp": int(time.time()) + 300,
        "iat": int(time.time()),
    } | changes
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test-key"})


def verifier(config, key):
    return CognitoTokenVerifier(
        config,
        keys=SimpleNamespace(
            get_signing_key_from_jwt=lambda _: SimpleNamespace(key=key.public_key()),
        ),
    )


def test_a_user_token_is_bound_to_this_resource_client_and_issuer(auth_config, signing_key):
    found = asyncio.run(
        verifier(auth_config, signing_key).verify_token(token(auth_config, signing_key))
    )
    assert found.subject == "alice"
    assert found.resource == auth_config.resource_url
    assert found.scopes == [auth_config.scope]
    assert found.claims["iss"] == auth_config.issuer


@pytest.mark.parametrize(
    "changes",
    [
        {"aud": "https://other.example/mcp"},
        {"aud": ["https://knoria.example/api/mcp", "https://other.example"]},
        {"client_id": "web-client"},
        {"iss": "https://other-issuer.example"},
        {"token_use": "id"},
        {"exp": 1},
        {"sub": ""},
    ],
)
def test_tokens_not_issued_for_mcp_are_refused(auth_config, signing_key, changes):
    found = asyncio.run(
        verifier(auth_config, signing_key).verify_token(token(auth_config, signing_key, **changes))
    )
    assert found is None


def test_forged_and_unbound_tokens_are_refused(auth_config, signing_key):
    check = verifier(auth_config, signing_key)
    encoded = token(auth_config, signing_key)
    assert asyncio.run(check.verify_token(encoded[:-20] + "tampered-signature")) is None
    claims = jwt.decode(encoded, options={"verify_signature": False})
    del claims["aud"]
    assert (
        asyncio.run(check.verify_token(jwt.encode(claims, signing_key, algorithm="RS256"))) is None
    )
    assert asyncio.run(check.verify_token("not-a-token")) is None


@pytest.mark.parametrize(
    "resource",
    [
        "http://external.example/mcp",
        "https://name:secret@host.example/mcp",
        "https://host.example/mcp?token=secret",
        "https://host.example/mcp#fragment",
        "https://host.example/mcp/",
        "https://host.example",
    ],
)
def test_remote_resource_urls_are_explicit_and_canonical(auth_config, resource):
    with pytest.raises(ValueError):
        AuthConfig(
            issuer=auth_config.issuer,
            resource_url=resource,
            client_id=auth_config.client_id,
            scope=auth_config.scope,
        )


def test_cors_contains_only_the_explicit_list_not_the_endpoint_or_localhost(auth_config):
    from dataclasses import replace

    configured = replace(auth_config, allowed_origins=("https://agent.example",))
    assert configured.origins == ["https://agent.example"]
    assert replace(auth_config, allowed_origins=()).origins == []
    for origin in ("*", "https://*.example", "https://agent.example/path", "null"):
        with pytest.raises(ValueError):
            replace(auth_config, allowed_origins=(origin,))
