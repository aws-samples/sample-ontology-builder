"""JSON artifacts in S3, with revalidated bodies for immutable knowledge resources."""

import re
import sys
from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock

import boto3
from botocore.exceptions import ClientError

from application.artifacts import ArtifactNotFound

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "S3ArtifactStore": ("answerer", "api", "evaluator", "steward", "worker", "mcp"),
}

# Published snapshots, and the evidence of what they define, claim a new version before
# writing; confirmed source contexts use a content-derived revision. Active pointers,
# clocks and question rows are never cached here. Even these bodies are checked against
# S3 on every read, so a replaced or deleted object and a storage-access failure cannot
# be hidden by a local entry.
_KNOWLEDGE_BODY = re.compile(
    r"projects/[^/]+/(?:knowledge/v[0-9]{4,}/(?:snapshot|evidence)\.json|"
    r"sources/[^/]+/context/[0-9a-f]{64}/revision\.json)"
)
_CACHE_BYTES = 32 * 1024 * 1024
_CACHE_ITEMS = 16


@dataclass(frozen=True, slots=True)
class _Body:
    text: str
    etag: str
    size: int


class S3ArtifactStore:
    def __init__(self, bucket: str, *, cache_bytes: int = _CACHE_BYTES) -> None:
        self._bucket = bucket
        self._s3 = boto3.client("s3")
        self._cache: OrderedDict[str, _Body] = OrderedDict()
        self._cached_bytes = 0
        self._cache_limit = max(0, cache_bytes)
        self._cache_lock = Lock()

    def _forget(self, key: str) -> None:
        with self._cache_lock:
            old = self._cache.pop(key, None)
            if old is not None:
                self._cached_bytes -= old.size

    def _remember(self, key: str, body: _Body) -> None:
        with self._cache_lock:
            old = self._cache.pop(key, None)
            if old is not None:
                self._cached_bytes -= old.size
            if body.size > self._cache_limit:
                return
            self._cache[key] = body
            self._cached_bytes += body.size
            while self._cached_bytes > self._cache_limit or len(self._cache) > _CACHE_ITEMS:
                _, expired = self._cache.popitem(last=False)
                self._cached_bytes -= expired.size

    def put_json(self, key: str, body: str) -> None:
        self._forget(key)
        try:
            self._s3.put_object(
                Bucket=self._bucket, Key=key, Body=body.encode(), ContentType="application/json"
            )
        finally:
            self._forget(key)

    def get_json(self, key: str) -> str:
        cacheable = self._cache_limit > 0 and _KNOWLEDGE_BODY.fullmatch(key) is not None
        with self._cache_lock:
            previous = self._cache.get(key) if cacheable else None
        options = {"IfNoneMatch": previous.etag} if previous is not None else {}
        try:
            found = self._s3.get_object(Bucket=self._bucket, Key=key, **options)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in {"NoSuchKey", "NotFound", "404"}:
                self._forget(key)
                raise ArtifactNotFound(key) from error
            if (
                previous is None
                or error.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 304
            ):
                self._forget(key)
                raise
            self._remember(key, previous)
            return previous.text
        stream = found["Body"]
        try:
            text: str = stream.read().decode()
        finally:
            stream.close()
        etag = found.get("ETag")
        if cacheable and isinstance(etag, str) and etag:
            # Python stores a Unicode string wider than its UTF-8 byte count when
            # needed. Charge its actual allocation and fixed entry overhead.
            size = sys.getsizeof(text) + sys.getsizeof(key) + sys.getsizeof(etag) + 256
            self._remember(key, _Body(text, etag, size))
        else:
            self._forget(key)
        return text

    def delete(self, key: str) -> None:
        self._forget(key)
        try:
            self._s3.delete_object(Bucket=self._bucket, Key=key)
        finally:
            self._forget(key)
