"""KMS operations: signing keys and short-lived login-state encryption are separate."""

import base64
import hashlib
import json
from typing import Any

import boto3
from botocore.config import Config

RUNS_AS = {
    "KmsOAuthSigner": ("mcp_auth",),
    "KmsLoginCipher": ("mcp_auth",),
    "KmsPublicKey": ("mcp_auth", "mcp"),
}


def base64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


class KmsOAuthSigner:
    def __init__(self, key_arn: str, kid: str, client: Any = None) -> None:
        if not key_arn or not kid:
            raise ValueError("An explicit signing key and key identifier are required.")
        self.key_arn, self.kid = key_arn, kid
        self.client = client or boto3.client("kms")

    def sign(self, claims: dict[str, Any]) -> str:
        header = {"alg": "RS256", "typ": "at+jwt", "kid": self.kid}
        parts = [
            base64url(json.dumps(part, separators=(",", ":"), sort_keys=True).encode())
            for part in (header, claims)
        ]
        message = ".".join(parts).encode("ascii")
        response = self.client.sign(
            KeyId=self.key_arn,
            Message=hashlib.sha256(message).digest(),
            MessageType="DIGEST",
            SigningAlgorithm="RSASSA_PKCS1_V1_5_SHA_256",
        )
        if (
            response.get("KeyId") != self.key_arn
            or response.get("SigningAlgorithm") != "RSASSA_PKCS1_V1_5_SHA_256"
        ):
            raise ValueError("Unexpected signing key response.")
        return ".".join([*parts, base64url(response["Signature"])])

    def public_key(self) -> bytes:
        return KmsPublicKey(self.key_arn, self.client).read()


class KmsPublicKey:
    def __init__(self, key_arn: str, client: Any = None) -> None:
        self.key_arn = key_arn
        self.client = client or boto3.client(
            "kms", config=Config(connect_timeout=2, read_timeout=2, retries={"max_attempts": 1})
        )

    def read(self) -> bytes:
        response = self.client.get_public_key(KeyId=self.key_arn)
        if (
            response.get("KeyId") != self.key_arn
            or response.get("KeyUsage") != "SIGN_VERIFY"
            or response.get("KeySpec") != "RSA_3072"
            or "RSASSA_PKCS1_V1_5_SHA_256" not in response.get("SigningAlgorithms", [])
        ):
            raise ValueError("Unexpected public signing key.")
        return bytes(response["PublicKey"])


class KmsLoginCipher:
    def __init__(self, key_arn: str, client: Any = None) -> None:
        if not key_arn:
            raise ValueError("A login-state encryption key is required.")
        self.key_arn = key_arn
        self.client = client or boto3.client("kms")

    def encrypt(self, value: dict[str, Any], transaction_id: str) -> str:
        plaintext = json.dumps(value, separators=(",", ":")).encode()
        if len(plaintext) > 4096:
            raise ValueError("Login secret payload is too large.")
        encrypted = self.client.encrypt(
            KeyId=self.key_arn,
            Plaintext=plaintext,
            EncryptionContext={"purpose": "mcp-login-state", "transaction_id": transaction_id},
        )
        return base64.b64encode(encrypted["CiphertextBlob"]).decode("ascii")

    def decrypt(self, value: str, transaction_id: str) -> dict[str, Any]:
        ciphertext = base64.b64decode(value, validate=True)
        response = self.client.decrypt(
            KeyId=self.key_arn,
            CiphertextBlob=ciphertext,
            EncryptionContext={"purpose": "mcp-login-state", "transaction_id": transaction_id},
        )
        if response.get("KeyId") != self.key_arn:
            raise ValueError("Unexpected decryption key.")
        decoded = json.loads(response["Plaintext"])
        if not isinstance(decoded, dict):
            raise ValueError("Invalid login secret payload.")
        return decoded
