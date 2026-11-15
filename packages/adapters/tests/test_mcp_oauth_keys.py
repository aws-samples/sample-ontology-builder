import hashlib
import json

import boto3
import jwt
import pytest
from botocore.stub import Stubber
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from adapters.mcp_oauth_keys import KmsLoginCipher, KmsOAuthSigner, base64url

ARN = "arn:aws:kms:ap-northeast-2:123456789012:key/test-key"


def client():
    return boto3.client(
        "kms", region_name="ap-northeast-2", aws_access_key_id="test", aws_secret_access_key="test"
    )


def test_kms_signs_the_exact_jwt_digest_with_a_fixed_algorithm():
    private = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    claims = {"iss": "https://knoria.example", "sub": "alice"}
    header = {"alg": "RS256", "typ": "at+jwt", "kid": "test-kid"}
    message = ".".join(
        base64url(json.dumps(part, sort_keys=True, separators=(",", ":")).encode())
        for part in (header, claims)
    ).encode()
    kms = client()
    with Stubber(kms) as stub:
        stub.add_response(
            "sign",
            {
                "KeyId": ARN,
                "SigningAlgorithm": "RSASSA_PKCS1_V1_5_SHA_256",
                "Signature": private.sign(message, padding.PKCS1v15(), hashes.SHA256()),
            },
            {
                "KeyId": ARN,
                "Message": hashlib.sha256(message).digest(),
                "MessageType": "DIGEST",
                "SigningAlgorithm": "RSASSA_PKCS1_V1_5_SHA_256",
            },
        )
        token = KmsOAuthSigner(ARN, "test-kid", kms).sign(claims)
        assert jwt.decode(token, private.public_key(), algorithms=["RS256"]) == claims
        assert jwt.get_unverified_header(token) == header
        stub.assert_no_pending_responses()


def test_login_cipher_binds_decryption_to_transaction_and_specific_key():
    kms = client()
    value = {"verifier": "secret", "nonce": "nonce"}
    with Stubber(kms) as stub:
        stub.add_response(
            "encrypt",
            {"CiphertextBlob": b"ciphertext", "KeyId": ARN},
            {
                "KeyId": ARN,
                "Plaintext": json.dumps(value, separators=(",", ":")).encode(),
                "EncryptionContext": {"purpose": "mcp-login-state", "transaction_id": "flow-a"},
            },
        )
        stub.add_response(
            "decrypt",
            {"Plaintext": json.dumps(value).encode(), "KeyId": ARN},
            {
                "KeyId": ARN,
                "CiphertextBlob": b"ciphertext",
                "EncryptionContext": {"purpose": "mcp-login-state", "transaction_id": "flow-a"},
            },
        )
        cipher = KmsLoginCipher(ARN, kms)
        encrypted = cipher.encrypt(value, "flow-a")
        assert "secret" not in encrypted
        assert cipher.decrypt(encrypted, "flow-a") == value
        stub.assert_no_pending_responses()


def test_a_mismatched_signing_key_never_produces_a_token():
    kms = client()
    with Stubber(kms) as stub:
        stub.add_response(
            "sign",
            {
                "KeyId": ARN + "-other",
                "SigningAlgorithm": "RSASSA_PKCS1_V1_5_SHA_256",
                "Signature": b"s",
            },
        )
        with pytest.raises(ValueError):
            KmsOAuthSigner(ARN, "kid", kms).sign({"sub": "alice"})
