"""Pinned KMS public keys, cached in each process independently of the HTTP authority."""

import threading
from types import SimpleNamespace
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_der_public_key

from adapters.mcp_oauth_keys import KmsPublicKey, base64url


class KeyUnavailable(RuntimeError):
    """Verification infrastructure failed; this is not an invalid credential."""


class PublicKeys:
    def __init__(self, key_arns: dict[str, str]) -> None:
        self.key_arns = key_arns
        self.keys: dict[str, RSAPublicKey] = {}
        self.lock = threading.Lock()

    def _get(self, kid: str) -> RSAPublicKey:
        with self.lock:
            if kid not in self.keys:
                try:
                    key = load_der_public_key(KmsPublicKey(self.key_arns[kid]).read())
                    if not isinstance(key, RSAPublicKey):
                        raise ValueError("The published key must be RSA.")
                except Exception as error:
                    raise KeyUnavailable("Public signing key is unavailable.") from error
                self.keys[kid] = key
            return self.keys[kid]

    @property
    def document(self) -> dict[str, Any]:
        keys = []
        for kid in self.key_arns:
            numbers = self._get(kid).public_numbers()

            def encode(number: int) -> str:
                return base64url(number.to_bytes((number.bit_length() + 7) // 8, "big"))

            keys.append(
                {
                    "kty": "RSA",
                    "use": "sig",
                    "alg": "RS256",
                    "kid": kid,
                    "n": encode(numbers.n),
                    "e": encode(numbers.e),
                }
            )
        return {"keys": keys}

    def get_signing_key_from_jwt(self, token: str) -> SimpleNamespace:
        return SimpleNamespace(key=self._get(jwt.get_unverified_header(token)["kid"]))
