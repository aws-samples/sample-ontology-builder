"""Immutable JSON artifacts in S3 (captured catalogs, profiles, knowledge snapshots)."""

from typing import Protocol

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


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
