"""Distributed token buckets; all applicable limits are charged in one transaction."""

import hashlib
import math
from collections.abc import Callable
from dataclasses import dataclass

from application.mcp_oauth.connections import ConcurrentState
from application.mcp_oauth.state import Change, Key, StateStore


@dataclass(frozen=True)
class Limit:
    category: str
    identifier: str
    requests: int
    period: int
    burst: int

    @property
    def key(self) -> Key:
        digest = hashlib.sha256(self.identifier.encode()).hexdigest()
        return Key(f"RATE#{self.category}#{digest}")


class RateLimited(Exception):
    def __init__(self, retry_after: int, category: str) -> None:
        super().__init__("rate_limit_exceeded")
        self.retry_after = max(1, retry_after)
        self.category = category


class RateLimits:
    def __init__(self, store: StateStore, now: Callable[[], int]) -> None:
        self.store, self.now = store, now

    def charge(self, limits: list[Limit], *, changes: tuple[Change, ...] = ()) -> None:
        if not limits or any(
            min(limit.requests, limit.period, limit.burst) < 1 for limit in limits
        ):
            raise ValueError("Positive rate budgets are required.")
        if len({limit.key for limit in limits}) != len(limits):
            raise ValueError("Duplicate rate budget.")
        for _ in range(8):
            now = self.now()
            budget_changes = []
            for limit in limits:
                snapshot = self.store.read(limit.key)
                capacity = limit.burst * limit.period
                if snapshot is None:
                    credit = capacity
                    at = now
                else:
                    saved = snapshot.value
                    if set(saved) != {"at", "credit"}:
                        raise ValueError("Invalid rate record.")
                    at = max(int(saved["at"]), now)
                    credit = min(
                        capacity,
                        int(saved["credit"]) + (at - int(saved["at"])) * limit.requests,
                    )
                if credit < limit.period:
                    raise RateLimited(
                        math.ceil((limit.period - credit) / limit.requests), limit.category
                    )
                budget_changes.append(
                    Change(
                        limit.key,
                        snapshot.version if snapshot else None,
                        {"at": at, "credit": credit - limit.period},
                        at + max(limit.period * 2, 3600),
                    )
                )
            if self.store.commit([*budget_changes, *changes]):
                return
            # A fixed mutation/condition that lost its version cannot succeed merely
            # by rereading the budget. Let its caller reread that state too.
            for change in changes:
                current = self.store.read(change.key)
                if (current.version if current else None) != change.expected:
                    raise ConcurrentState
        raise ConcurrentState


def ingress_limits(path: str, ip_fingerprint: str) -> list[Limit]:
    if path.endswith("/authorize"):
        return [Limit("authorize-ip", ip_fingerprint, 60, 60, 20)]
    if path.endswith("/token"):
        return [Limit("token-ip", ip_fingerprint, 120, 60, 30)]
    if path.endswith("/register"):
        # The global budget is charged atomically with a validated registration.
        return [Limit("register-ip", ip_fingerprint, 10, 3600, 3)]
    # Consent/callback/start cannot bypass the login-flow IP budget.
    return [Limit("login-ip", ip_fingerprint, 60, 60, 20)]


def client_limit(path: str, client_id: str) -> Limit:
    if path.endswith("/token"):
        return Limit("token-client", client_id, 6000, 60, 600)
    return Limit("authorize-client", client_id, 3000, 60, 300)
