"""Versioned, atomic state. Missing records never mean unrestricted authorization."""

from copy import deepcopy
from dataclasses import dataclass
from threading import RLock
from typing import Any, Protocol


@dataclass(frozen=True)
class Key:
    pk: str
    sk: str = "STATE"


@dataclass(frozen=True)
class Snapshot:
    key: Key
    version: int
    value: dict[str, Any]


@dataclass(frozen=True)
class Change:
    key: Key
    expected: int | None
    value: dict[str, Any] | None
    expires_at: int | None = None
    check_only: bool = False


class StateStore(Protocol):
    def read(self, key: Key) -> Snapshot | None: ...
    def commit(self, changes: list[Change]) -> bool:
        """All changes or none. False only for an optimistic concurrency conflict."""
        ...


def validate_changes(changes: list[Change]) -> None:
    if not 1 <= len(changes) <= 100:
        raise ValueError("A state transaction requires between 1 and 100 changes.")
    if len({change.key for change in changes}) != len(changes):
        raise ValueError("A transaction may change each record only once.")
    if any(
        change.value is None and change.expected is None and not change.check_only
        for change in changes
    ):
        raise ValueError("Deleting a state record requires its observed version.")
    if any(change.check_only and change.value is not None for change in changes):
        raise ValueError("A state condition cannot write a value.")


class MemoryStateStore:
    """The same compare-and-swap semantics as Dynamo, including concurrent callers."""

    def __init__(self) -> None:
        self._records: dict[Key, Snapshot] = {}
        self._lock = RLock()

    def read(self, key: Key) -> Snapshot | None:
        with self._lock:
            return deepcopy(self._records.get(key))

    def commit(self, changes: list[Change]) -> bool:
        validate_changes(changes)
        with self._lock:
            for change in changes:
                current = self._records.get(change.key)
                if (current.version if current else None) != change.expected:
                    return False
            for change in changes:
                if change.check_only:
                    continue
                if change.value is None:
                    del self._records[change.key]
                else:
                    self._records[change.key] = Snapshot(
                        change.key, (change.expected or 0) + 1, deepcopy(change.value)
                    )
            return True
