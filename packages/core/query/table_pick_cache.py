"""Bounded in-process reuse of validated table IDs, never answers, SQL or permissions."""

import hashlib
import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from typing import Any, cast


def digest(value: Any) -> str:
    """An exact JSON value; unsupported configuration disables reuse at the caller."""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def request_key(client: Any, request: dict[str, Any]) -> Hashable | None:
    """Only explicitly participating wrappers may describe their prepared request.

    Looking on the concrete type avoids accidentally skipping a wrapper's transforms
    through __getattr__ forwarding. Unknown wrappers, including subclasses, opt out.
    Cancellation (a BaseException) still propagates from the outer stopping wrapper.
    """
    method = vars(type(client)).get("table_pick_cache_key")
    if not callable(method):
        return None
    try:
        key = method(client, request)
        if key is not None:
            hash(key)
        return cast(Hashable | None, key)
    except Exception:
        return None


@dataclass(frozen=True)
class _Entry:
    expires: float
    ids: tuple[str, ...]


class TablePickCache:
    """Owned by one runner; misses do their model work outside the lock.

    Parallel misses may make separate requests. No request waits on another person's
    model call, cancellation or budget. Only small ID tuples and hashed keys survive.
    """

    def __init__(
        self,
        *,
        capacity: int = 128,
        ttl: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.capacity, self.ttl, self.clock = max(0, capacity), max(0.0, ttl), clock
        self._entries: OrderedDict[Hashable, _Entry] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Hashable) -> tuple[str, ...] | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if entry.expires <= self.clock():
                del self._entries[key]
                return None
            self._entries.move_to_end(key)
            return entry.ids

    def put(self, key: Hashable, ids: list[str]) -> None:
        # Linking currently asks for 8 or 16; large/unusual inputs keep the normal path.
        if not self.capacity or not self.ttl or not ids or len(ids) > 32:
            return
        if sum(len(value) for value in ids) > 8192:
            return
        with self._lock:
            now = self.clock()
            for stale in [key for key, entry in self._entries.items() if entry.expires <= now]:
                del self._entries[stale]
            self._entries[key] = _Entry(now + self.ttl, tuple(ids))
            self._entries.move_to_end(key)
            while len(self._entries) > self.capacity:
                self._entries.popitem(last=False)

    def discard(self, key: Hashable) -> None:
        with self._lock:
            self._entries.pop(key, None)
