import hashlib
import runpy
from pathlib import Path
from types import SimpleNamespace

import boto3

SCRIPT = Path(__file__).resolve().parents[2] / "packages/infra/assets/origin-digest/index.py"


def test_deployment_returns_only_hash_and_pinned_version(monkeypatch):
    calls = []
    secret = "private-origin-value"

    def read(**kwargs):
        calls.append(kwargs)
        return {"SecretString": secret, "VersionId": "immutable-version"}

    monkeypatch.setattr(boto3, "client", lambda _: SimpleNamespace(get_secret_value=read))
    handler = runpy.run_path(str(SCRIPT))["handler"]
    result = handler(
        {"RequestType": "Create", "ResourceProperties": {"SecretArn": "origin-arn"}}, None
    )
    assert result["Data"] == {
        "Digest": hashlib.sha256(secret.encode()).hexdigest(),
        "VersionId": "immutable-version",
    }
    assert secret not in str(result)
    handler(
        {
            "RequestType": "Update",
            "ResourceProperties": {"SecretArn": "origin-arn", "VersionId": "new-version"},
        },
        None,
    )
    assert calls[-1] == {"SecretId": "origin-arn", "VersionId": "new-version"}
    before = list(calls)
    deleted = handler(
        {"RequestType": "Delete", "ResourceProperties": {"SecretArn": "origin-arn"}}, None
    )
    assert calls == before and "Data" not in deleted


def test_missing_pinned_version_fails_without_using_current_version(monkeypatch):
    import pytest
    from botocore.exceptions import ClientError

    calls = []

    def missing(**kwargs):
        calls.append(kwargs)
        raise ClientError({"Error": {"Code": "ResourceNotFoundException"}}, "GetSecretValue")

    monkeypatch.setattr(boto3, "client", lambda _: SimpleNamespace(get_secret_value=missing))
    handler = runpy.run_path(str(SCRIPT))["handler"]
    with pytest.raises(ValueError, match="configured origin secret version is unavailable"):
        handler(
            {
                "RequestType": "Update",
                "ResourceProperties": {"SecretArn": "origin-arn", "VersionId": "deleted-version"},
            },
            None,
        )
    assert calls == [{"SecretId": "origin-arn", "VersionId": "deleted-version"}]
