"""JSON artifact storage, independent of the persistence implementation."""

from typing import Protocol

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


class ArtifactNotFound(KeyError):
    """The requested artifact does not exist; access and transport failures are distinct."""


class ArtifactStore(Protocol):
    def put_json(self, key: str, body: str) -> None: ...
    def get_json(self, key: str) -> str:
        """Read an artifact, raising ArtifactNotFound only when it does not exist."""
        ...

    def delete(self, key: str) -> None: ...


class InMemoryArtifactStore:
    def __init__(self) -> None:
        self._items: dict[str, str] = {}

    def put_json(self, key: str, body: str) -> None:
        self._items[key] = body

    def get_json(self, key: str) -> str:
        try:
            return self._items[key]
        except KeyError:
            raise ArtifactNotFound(key) from None

    def delete(self, key: str) -> None:
        self._items.pop(key, None)

    def delete_prefix(self, prefix: str) -> None:
        """Every key under the folder `prefix` (S3Prefixes.delete_prefix's stand-in)."""
        for key in [k for k in self._items if k.startswith(prefix)]:
            self._items.pop(key, None)
