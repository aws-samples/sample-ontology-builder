"""CIMD fetches only operator-approved hosts. No global queue, FIFO or daily admission pool."""

import hashlib
import ipaddress
import re
import secrets
from collections import Counter
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from application.mcp_oauth.connections import ConcurrentState
from application.mcp_oauth.rate_limits import Limit, RateLimited, RateLimits
from application.mcp_oauth.state import Change, Key, StateStore

FRESH_SECONDS = 300
STALE_SECONDS = 300
FAILURE_SECONDS = 60
DOCUMENTS_PER_HOST = 16


class MetadataUnavailable(RuntimeError):
    """Retryable discovery failure; existing connections use their own pinned document."""


def cache_key(kind: str, url: str, slots: int | None = None) -> Key:
    digest = hashlib.sha256(url.encode()).hexdigest()
    suffix = str(int(digest, 16) % slots) if slots else digest
    return Key(f"CLIENT#CIMD#{kind}#{suffix}")


def validate_hosts(hosts: set[str]) -> frozenset[str]:
    if len(hosts) > 32:
        raise ValueError("At most 32 trusted CIMD hosts may be configured.")
    for host in hosts:
        if (
            host != host.lower()
            or host.endswith(".")
            or not re.fullmatch(
                r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",
                host,
            )
        ):
            raise ValueError(
                "CIMD hosts must be exact lowercase DNS names without wildcards or ports."
            )
        try:
            ipaddress.ip_address(host)
        except ValueError:
            continue
        raise ValueError("CIMD hosts must be reviewed DNS names, not IP literals.")
    return frozenset(hosts)


class ClientMetadataCache:
    def __init__(
        self,
        store: StateStore,
        now: Callable[[], int],
        hosts: set[str],
        documents: set[str] | None = None,
    ) -> None:
        self.store, self.now = store, now
        self.hosts = validate_hosts(hosts)
        self.documents = frozenset(documents or ())
        counts = Counter(self.host(url) for url in self.documents)
        if any(count > DOCUMENTS_PER_HOST for count in counts.values()):
            raise ValueError("At most 16 reviewed CIMD document URLs may be configured per host.")
        self.limits = RateLimits(store, now)

    def host(self, url: str) -> str:
        if (
            url not in self.documents
            or len(url) > 2048
            or any(ord(ch) <= 32 or ord(ch) == 127 for ch in url)
        ):
            raise ValueError("This CIMD document URL is not approved. Register this app with DCR.")
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in self.hosts
            or parsed.username
            or parsed.password
            or "?" in url
            or "#" in url
            or parsed.port not in (None, 443)
            or parsed.path in {"", "/"}
        ):
            raise ValueError("This CIMD host is not approved. Register this app with DCR.")
        return parsed.hostname

    def get(
        self,
        url: str,
        fetch: Callable[[], dict[str, Any]],
        ip: str | None,
        *,
        network: str | None = None,
        fetch_allowed: bool = True,
    ) -> dict[str, Any]:
        host = self.host(url)  # Before any read, write, DNS lookup, or network budget.
        key = cache_key("document", url)
        cached = self.store.read(key)

        def usable(grace: int = 0) -> dict[str, Any] | None:
            if cached and int(cached.value["fresh_until"]) + grace > self.now():
                return dict(cached.value["client"])
            return None

        if fresh := usable():
            return fresh
        if not fetch_allowed:
            if stale := usable(STALE_SECONDS):
                return stale
            raise MetadataUnavailable
        failed = self.store.read(cache_key("failure", url, 1024))
        if (
            failed
            and failed.value.get("url_digest") == hashlib.sha256(url.encode()).hexdigest()
            and int(failed.value["until"]) > self.now()
        ):
            if stale := usable(STALE_SECONDS):
                return stale
            raise MetadataUnavailable
        host_key = cache_key("host", host)
        state = self.store.read(host_key)
        prior: dict[str, Any] = dict(state.value) if state else {"lease_until": 0}
        digest = hashlib.sha256(url.encode()).hexdigest()
        if int(prior["lease_until"]) > self.now():
            if stale := usable(STALE_SECONDS):
                return stale
            raise MetadataUnavailable  # Never wait inside the authorization Lambda.
        nonce = secrets.token_hex(16)
        claim = Change(
            host_key,
            state.version if state else None,
            {"nonce": nonce, "lease_until": self.now() + 5},
            self.now() + 60,
        )
        limits = [Limit("metadata-ip", ip, 6, 60, 2)] if ip else []
        if network:
            limits.append(Limit("metadata-network", network, 6, 60, 2))
        try:
            if limits:
                self.limits.charge(limits, changes=(claim,))
            elif not self.store.commit([claim]):
                raise ConcurrentState
        except RateLimited, ConcurrentState:
            if stale := usable(STALE_SECONDS):
                return stale
            raise MetadataUnavailable from None
        lease = self.store.read(host_key)
        try:
            if lease is None or lease.value.get("nonce") != nonce:
                raise MetadataUnavailable
            try:
                result = fetch()
            except (MetadataUnavailable, ValueError) as failure:
                failure_key = cache_key("failure", url, 1024)
                old = self.store.read(failure_key)
                self.store.commit(
                    [
                        Change(
                            failure_key,
                            old.version if old else None,
                            {"url_digest": digest, "until": self.now() + FAILURE_SECONDS},
                            self.now() + FAILURE_SECONDS,
                        )
                    ]
                )
                if stale := usable(STALE_SECONDS):
                    return stale
                raise MetadataUnavailable from failure
            if not self.store.commit(
                [
                    Change(
                        key,
                        cached.version if cached else None,
                        {"client": result, "fresh_until": self.now() + FRESH_SECONDS},
                        self.now() + FRESH_SECONDS + STALE_SECONDS,
                    ),
                    Change(host_key, lease.version, {"lease_until": 0}, self.now() + 60),
                ]
            ):
                raise MetadataUnavailable
            return result
        finally:
            current = self.store.read(host_key)
            if current and current.value.get("nonce") == nonce:
                self.store.commit(
                    [
                        Change(
                            host_key,
                            current.version,
                            {"lease_until": 0},
                            self.now() + 60,
                        )
                    ]
                )
