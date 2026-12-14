"""Deployment-only: a KMS key's public half as PEM, for CloudFront's field-level encryption
(CloudFront takes the RSA public key as PEM, KMS gives it as DER). GetPublicKey alone: the
private half never leaves KMS, and nothing returned is secret."""

import base64
import textwrap
from typing import Any

import boto3


def handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    key = event["ResourceProperties"]["KeyArn"]
    if event["RequestType"] == "Delete":
        return {"PhysicalResourceId": event.get("PhysicalResourceId", key)}
    found = boto3.client("kms").get_public_key(KeyId=key)
    # CloudFront's field-level encryption takes RSA 2048 only; KMS's padding for it is OAEP
    # with SHA-256 (packages/apps/worker/src/knoria_worker/connection_password.py).
    if (
        found["KeySpec"] != "RSA_2048"
        or found["KeyUsage"] != "ENCRYPT_DECRYPT"
        or "RSAES_OAEP_SHA_256" not in found.get("EncryptionAlgorithms", [])
    ):
        raise ValueError("The key is not an RSA 2048 encryption key with RSAES_OAEP_SHA_256.")
    body = "\n".join(textwrap.wrap(base64.b64encode(found["PublicKey"]).decode(), 64))
    pem = f"-----BEGIN PUBLIC KEY-----\n{body}\n-----END PUBLIC KEY-----\n"
    return {"PhysicalResourceId": key, "Data": {"Pem": pem}}
