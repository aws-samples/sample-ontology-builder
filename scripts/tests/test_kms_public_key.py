import runpy
from pathlib import Path
from types import SimpleNamespace

import boto3
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

SCRIPT = Path(__file__).resolve().parents[2] / "packages/infra/assets/kms-public-key/index.py"
KEY = "arn:aws:kms:ap-northeast-2:123456789012:key/11111111-aaaa"


@pytest.fixture
def kms(monkeypatch):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    found = {
        "KeyId": KEY,
        "PublicKey": private.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        ),
        "KeySpec": "RSA_2048",
        "KeyUsage": "ENCRYPT_DECRYPT",
        "EncryptionAlgorithms": ["RSAES_OAEP_SHA_1", "RSAES_OAEP_SHA_256"],
    }
    calls = []

    def get_public_key(**kwargs):
        calls.append(kwargs)
        return found

    client = SimpleNamespace(get_public_key=get_public_key, calls=calls, found=found)
    monkeypatch.setattr(boto3, "client", lambda service: client)
    return SimpleNamespace(client=client, private=private)


def test_deployment_returns_the_keys_public_half_as_the_pem_cloudfront_takes(kms):
    handler = runpy.run_path(str(SCRIPT))["handler"]
    result = handler({"RequestType": "Create", "ResourceProperties": {"KeyArn": KEY}}, None)
    pem = result["Data"]["Pem"]
    assert pem.startswith("-----BEGIN PUBLIC KEY-----\n")
    assert pem.endswith("\n-----END PUBLIC KEY-----\n")
    assert all(len(line) <= 64 for line in pem.splitlines())
    loaded = serialization.load_pem_public_key(pem.encode())
    assert loaded.public_numbers() == kms.private.public_key().public_numbers()
    assert result["PhysicalResourceId"] == KEY
    assert kms.client.calls == [{"KeyId": KEY}]  # GetPublicKey alone: no private material
    assert set(result["Data"]) == {"Pem"}


def test_a_key_cloudfront_cannot_encrypt_with_is_refused_at_deploy(kms):
    handler = runpy.run_path(str(SCRIPT))["handler"]
    for wrong in (
        {"KeySpec": "RSA_4096"},
        {"KeyUsage": "SIGN_VERIFY"},
        {"EncryptionAlgorithms": ["RSAES_OAEP_SHA_1"]},
    ):
        kms.client.found.update(wrong)
        with pytest.raises(ValueError, match="RSA 2048"):
            handler({"RequestType": "Update", "ResourceProperties": {"KeyArn": KEY}}, None)
        kms.client.found.update(
            KeySpec="RSA_2048",
            KeyUsage="ENCRYPT_DECRYPT",
            EncryptionAlgorithms=["RSAES_OAEP_SHA_256"],
        )


def test_deleting_reads_nothing(kms):
    handler = runpy.run_path(str(SCRIPT))["handler"]
    deleted = handler(
        {"RequestType": "Delete", "PhysicalResourceId": KEY, "ResourceProperties": {"KeyArn": KEY}},
        None,
    )
    assert deleted == {"PhysicalResourceId": KEY}
    assert kms.client.calls == []
