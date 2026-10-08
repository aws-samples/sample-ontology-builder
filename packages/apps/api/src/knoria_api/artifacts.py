"""Immutable JSON artifacts in S3 (captured catalogs, profiles, knowledge snapshots)."""

from typing import Protocol

import boto3

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "S3ArtifactStore": ("answerer", "api", "steward", "worker"),
}


class ArtifactStore(Protocol):
    def put_json(self, key: str, body: str) -> None: ...
    def get_json(self, key: str) -> str: ...
    def delete(self, key: str) -> None: ...


class InMemoryArtifactStore:
    def __init__(self) -> None:
        self._items: dict[str, str] = {}

    def put_json(self, key: str, body: str) -> None:
        self._items[key] = body

    def get_json(self, key: str) -> str:
        return self._items[key]

    def delete(self, key: str) -> None:
        self._items.pop(key, None)


class S3ArtifactStore:
    def __init__(self, bucket: str) -> None:
        self._bucket = bucket
        self._s3 = boto3.client("s3")

    def put_json(self, key: str, body: str) -> None:
        self._s3.put_object(
            Bucket=self._bucket, Key=key, Body=body.encode(), ContentType="application/json"
        )

    def get_json(self, key: str) -> str:
        return self._s3.get_object(Bucket=self._bucket, Key=key)["Body"].read().decode()

    def delete(self, key: str) -> None:
        self._s3.delete_object(Bucket=self._bucket, Key=key)
