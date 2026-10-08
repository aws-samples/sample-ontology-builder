import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from application.settings import Settings
from knoria_api.auth import CognitoAuthenticator, Unauthenticated

SETTINGS = Settings(
    auth_mode="cognito",
    cognito_region="ap-northeast-2",
    cognito_user_pool_id="ap-northeast-2_TEST",
    cognito_client_id="client-123",
)
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FixedJwks:
    def get_signing_key_from_jwt(self, token):
        return jwt.PyJWK.from_dict(
            {**jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True), "alg": "RS256"}
        )


@pytest.fixture
def authenticator():
    auth = CognitoAuthenticator(SETTINGS)
    auth._keys = FixedJwks()
    return auth


def token(key=KEY, **overrides):
    claims = {
        "sub": "user-1",
        "username": "yunwoong",
        "iss": SETTINGS.cognito_issuer,
        "client_id": "client-123",
        "token_use": "access",
        "exp": int(time.time()) + 300,
    } | overrides
    return "Bearer " + jwt.encode(claims, key, algorithm="RS256")


def test_valid_access_token(authenticator):
    principal = authenticator.authenticate(token())

    assert (principal.sub, principal.username) == ("user-1", "yunwoong")


@pytest.mark.parametrize(
    "bad",
    [
        {"client_id": "someone-else"},
        {"token_use": "id"},
        {"iss": "https://cognito-idp.ap-northeast-2.amazonaws.com/other-pool"},
        {"exp": int(time.time()) - 10},
    ],
    ids=["other client", "id token", "other issuer", "expired"],
)
def test_rejected_claims(authenticator, bad):
    with pytest.raises(Unauthenticated):
        authenticator.authenticate(token(**bad))


def test_rejected_signature(authenticator):
    with pytest.raises(Unauthenticated):
        authenticator.authenticate(token(key=OTHER_KEY))


@pytest.mark.parametrize("header", ["", "Bearer", "Basic abc", "Bearer not-a-jwt"])
def test_rejected_header(authenticator, header):
    with pytest.raises(Unauthenticated):
        authenticator.authenticate(header)
