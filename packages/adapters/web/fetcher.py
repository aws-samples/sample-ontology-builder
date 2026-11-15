"""Web pages fetched for a web document source.

Polite: a few requests a second to a host (`per_second`, every thread sharing the
pace), a User-Agent naming Knoria, a retry with backoff on 429 and 5xx (Retry-After
honoured, bounded), a timeout. Cheap to run again: a page's ETag and Last-Modified are
kept on disk with its body (`cache_dir`), and asked about (If-None-Match,
If-Modified-Since); a 304 is the kept body.

Guarded against server-side request forgery, in the fetcher itself: http(s) only, no
user in the URL, only the allowed hosts and ports; the host's name resolved here and
every address it has checked (no private, loopback, link-local, metadata, multicast,
reserved or otherwise non-global address, IPv4 or IPv6, an IPv4 inside an IPv6 one
included), then the connection made to the checked address itself, so a second lookup
cannot answer differently (DNS rebinding). Redirects are followed here, each hop checked
the same way, a hop to a host not allowed refused, and their number bounded; so is a
body's size, unpacked.

urllib3, not httpx: it ships with botocore in every function's bundle, and adapters
import no httpx (application/tests/test_import_boundaries.py).
"""

import hashlib
import ipaddress
import json
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import urllib3

USER_AGENT = "Knoria/0.1 (document source reader; honours robots.txt)"
DEFAULT_PORTS = {"http": 80, "https": 443}
MAX_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 5
RETRY_STATUSES = {429, 500, 502, 503, 504}
MOST_BACKOFF = 30.0
# Cloud instance metadata services, named apart for the reason they are refused.
_METADATA = {
    ipaddress.ip_address(a)
    for a in ("169.254.169.254", "169.254.170.2", "fd00:ec2::254", "100.100.100.200")
}

type Address = ipaddress.IPv4Address | ipaddress.IPv6Address
type Resolve = Callable[[str, int], list[str]]


class Refused(ValueError):
    """A URL the guard does not fetch; the message says why."""


def address_refusal(address: Address) -> str | None:
    """Why an address is not one to connect to, or None for a public one."""
    if address in _METADATA:
        return "metadata"
    if isinstance(address, ipaddress.IPv6Address):
        inner = address.ipv4_mapped or address.sixtofour or (address.teredo or (None, None))[1]
        if inner is not None:
            reason = address_refusal(inner)
            if reason:
                return reason
        if address.is_site_local:
            return "private"
    for reason, flag in (
        ("unspecified", address.is_unspecified),
        ("loopback", address.is_loopback),
        ("link_local", address.is_link_local),
        ("multicast", address.is_multicast),
        ("reserved", address.is_reserved),
        ("private", address.is_private),
    ):
        if flag:
            return reason
    if not address.is_global:
        return "not_global"
    return None


def resolve(host: str, port: int) -> list[str]:
    """Every address the host's name has (a literal address is itself)."""
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as error:
        raise Refused(f"unresolved: {host}") from error
    return list(dict.fromkeys(str(info[4][0]).split("%", 1)[0] for info in found))


@dataclass
class Fetched:
    url: str
    final_url: str
    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    error: str | None = None
    from_cache: bool = False
    attempts: int = 0
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.error is None and 200 <= self.status < 300

    def text(self) -> str:
        kind = self.headers.get("content-type", "")
        charset = "utf-8"
        for part in kind.split(";")[1:]:
            name, _, value = part.strip().partition("=")
            if name.lower() == "charset" and value:
                charset = value.strip("\"'")
        try:
            return self.body.decode(charset, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


@dataclass
class Counts:
    requests: int = 0
    retries: int = 0
    not_modified: int = 0
    bytes: int = 0
    refused: int = 0


class _Pace:
    """At most `per_second` requests a second to each host, across threads."""

    def __init__(self, per_second: float, sleep: Callable[[float], None]) -> None:
        self.interval = 1.0 / per_second if per_second > 0 else 0.0
        self.sleep = sleep
        self.next: dict[str, float] = {}
        self.lock = threading.Lock()

    def wait(self, host: str) -> None:
        with self.lock:
            now = time.monotonic()
            slot = max(now, self.next.get(host, now))
            self.next[host] = slot + self.interval
        if slot > now:
            self.sleep(slot - now)


class Fetcher:
    def __init__(
        self,
        *,
        hosts: set[str],
        ports: set[int] | None = None,
        per_second: float = 3.0,
        timeout: float = 20.0,
        max_bytes: int = MAX_BYTES,
        max_redirects: int = MAX_REDIRECTS,
        retries: int = 3,
        cache_dir: Path | None = None,
        user_agent: str = USER_AGENT,
        connections: int = 8,
        cache_only: bool = False,
        resolver: Resolve = resolve,
        refusal: Callable[[Address], str | None] = address_refusal,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.hosts = {h.lower() for h in hosts}
        self.ports = ports or set(DEFAULT_PORTS.values())
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.max_redirects = max_redirects
        self.retries = retries
        self.cache_dir = cache_dir
        self.user_agent = user_agent
        self.connections = connections
        # Read again from the cache alone, asking nothing (a reading's code changed).
        self.cache_only = cache_only
        self.resolver = resolver
        self.refusal = refusal
        self.sleep = sleep
        self.pace = _Pace(per_second, sleep)
        self.counts = Counts()
        self._pools: dict[tuple[str, str, int, str], urllib3.HTTPConnectionPool] = {}
        self._lock = threading.Lock()

    def close(self) -> None:
        """Release pools when a bounded, one-off fetch is finished."""
        with self._lock:
            pools, self._pools = self._pools, {}
        for pool in pools.values():
            pool.close()

    # The guard.

    def check(self, url: str) -> tuple[str, str, int, str]:
        """The URL's scheme, host, port and the checked address to connect to; Refused
        when the URL or any address its host has is not one to fetch."""
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError as error:
            raise Refused(f"malformed: {url[:200]}") from error
        scheme = parts.scheme.lower()
        if scheme not in DEFAULT_PORTS:
            raise Refused(f"scheme: {scheme or '-'}")
        if parts.username or parts.password:
            raise Refused("credentials in the URL")
        host = (parts.hostname or "").lower().rstrip(".")
        if not host:
            raise Refused("no host")
        port = port or DEFAULT_PORTS[scheme]
        netloc = host if port == DEFAULT_PORTS[scheme] else f"{host}:{port}"
        if host not in self.hosts and netloc not in self.hosts:
            raise Refused(f"other_host: {host}")
        if port not in self.ports:
            raise Refused(f"port: {port}")
        addresses = self.resolver(host, port)
        if not addresses:
            raise Refused(f"unresolved: {host}")
        for value in addresses:
            try:
                address = ipaddress.ip_address(value)
            except ValueError as error:
                raise Refused(f"address: {value}") from error
            reason = self.refusal(address)
            if reason:
                raise Refused(f"{reason}: {host} {value}")
        return scheme, host, port, addresses[0]

    # The connection.

    def _pool(self, scheme: str, host: str, port: int, ip: str) -> urllib3.HTTPConnectionPool:
        key = (scheme, host, port, ip)
        with self._lock:
            pool = self._pools.get(key)
            if pool is None:
                if scheme == "https":
                    pool = urllib3.HTTPSConnectionPool(
                        ip,
                        port,
                        maxsize=self.connections,
                        server_hostname=host,
                        assert_hostname=host,
                        cert_reqs="CERT_REQUIRED",
                    )
                else:
                    pool = urllib3.HTTPConnectionPool(ip, port, maxsize=self.connections)
                self._pools[key] = pool
        return pool

    def _once(
        self, url: str, headers: dict[str, str], max_bytes: int
    ) -> tuple[int, dict[str, str], bytes]:
        scheme, host, port, ip = self.check(url)
        parts = urlsplit(url)
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        netloc = host if port == DEFAULT_PORTS[scheme] else f"{host}:{port}"
        self.pace.wait(host)
        with self._lock:
            self.counts.requests += 1
        response = self._pool(scheme, host, port, ip).urlopen(
            "GET",
            target,
            headers={**headers, "Host": netloc},
            redirect=False,
            retries=False,
            preload_content=False,
            assert_same_host=False,
            timeout=urllib3.Timeout(connect=self.timeout, read=self.timeout),
        )
        try:
            said = {k.lower(): v for k, v in response.headers.items()}
            length = said.get("content-length", "")
            if length.isdigit() and int(length) > max_bytes:
                raise Refused(f"too_large: {length} bytes")
            body = bytearray()
            for chunk in response.stream(64 * 1024, decode_content=True):
                body += chunk
                if len(body) > max_bytes:
                    raise Refused(f"too_large: over {max_bytes} bytes")
        except BaseException:
            # Not read to its end: the connection is not one to use again.
            response.close()
            raise
        response.release_conn()
        with self._lock:
            self.counts.bytes += len(body)
        return response.status, said, bytes(body)

    def _backoff(self, attempt: int, headers: dict[str, str]) -> float:
        said = headers.get("retry-after", "").strip()
        if said.isdigit():
            return min(float(said), MOST_BACKOFF)
        if said:
            try:
                return min(
                    max(0.0, parsedate_to_datetime(said).timestamp() - time.time()), MOST_BACKOFF
                )
            except TypeError, ValueError:
                pass
        return min(2.0**attempt, MOST_BACKOFF)

    # The cache.

    def _kept(self, url: str) -> tuple[Path, Path] | None:
        if self.cache_dir is None:
            return None
        key = hashlib.sha256(url.encode()).hexdigest()
        folder = self.cache_dir / key[:2]
        return folder / f"{key}.json", folder / f"{key}.body"

    def _cached(self, url: str) -> Fetched | None:
        kept = self._kept(url)
        if kept is None or not kept[0].exists() or not kept[1].exists():
            return None
        meta: dict[str, Any] = json.loads(kept[0].read_text(encoding="utf-8"))
        return Fetched(
            url=url,
            final_url=str(meta["final_url"]),
            status=int(meta["status"]),
            headers=dict(meta["headers"]),
            body=kept[1].read_bytes(),
            from_cache=True,
        )

    def _keep(self, fetched: Fetched) -> None:
        kept = self._kept(fetched.url)
        if kept is None:
            return
        kept[0].parent.mkdir(parents=True, exist_ok=True)
        kept[1].write_bytes(fetched.body)
        headers = {
            k: v
            for k, v in fetched.headers.items()
            if k in {"etag", "last-modified", "content-type"}
        }
        kept[0].write_text(
            json.dumps(
                {
                    "url": fetched.url,
                    "final_url": fetched.final_url,
                    "status": fetched.status,
                    "headers": headers,
                }
            ),
            encoding="utf-8",
        )

    # A fetch.

    def get(
        self,
        url: str,
        *,
        max_bytes: int | None = None,
        validators: dict[str, str] | None = None,
    ) -> Fetched:
        """The URL's response after its redirects; `error` says why when there is none
        (refused by the guard, too many redirects, failed after the retries).
        `validators` (an earlier response's etag and last-modified, kept by the caller)
        ask whether it changed: unchanged, the answer is a 304 with no body."""
        started = time.monotonic()
        bound = max_bytes or self.max_bytes
        cached = self._cached(url)
        if self.cache_only:
            if cached is None:
                return Fetched(url, url, 0, error="not_cached")
            return cached
        base = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.5",
            "Accept-Encoding": "gzip, deflate",
        }
        current, attempts = url, 0
        status, headers, body = 0, {}, b""
        try:
            for hop in range(self.max_redirects + 1):
                asked = dict(base)
                known = cached.headers if cached is not None else (validators or {})
                if current == url:
                    if known.get("etag"):
                        asked["If-None-Match"] = known["etag"]
                    if known.get("last-modified"):
                        asked["If-Modified-Since"] = known["last-modified"]
                for attempt in range(self.retries + 1):
                    attempts += 1
                    try:
                        status, headers, body = self._once(current, asked, bound)
                    except urllib3.exceptions.HTTPError, OSError:
                        if attempt == self.retries:
                            raise
                        with self._lock:
                            self.counts.retries += 1
                        self.sleep(self._backoff(attempt, {}))
                        continue
                    if status in RETRY_STATUSES and attempt < self.retries:
                        with self._lock:
                            self.counts.retries += 1
                        self.sleep(self._backoff(attempt, headers))
                        continue
                    break
                if status in {301, 302, 303, 307, 308} and headers.get("location"):
                    if hop == self.max_redirects:
                        raise Refused(f"too_many_redirects: over {self.max_redirects}")
                    current = urljoin(current, headers["location"].strip())
                    continue
                break
        except Refused as refused:
            with self._lock:
                self.counts.refused += 1
            return Fetched(
                url,
                current,
                0,
                error=f"refused: {refused}",
                attempts=attempts,
                seconds=time.monotonic() - started,
            )
        except (urllib3.exceptions.HTTPError, OSError) as error:
            return Fetched(
                url,
                current,
                0,
                error=f"failed: {type(error).__name__}: {error}"[:300],
                attempts=attempts,
                seconds=time.monotonic() - started,
            )
        seconds = time.monotonic() - started
        if status == 304 and cached is not None:
            with self._lock:
                self.counts.not_modified += 1
            cached.attempts, cached.seconds = attempts, seconds
            return cached
        fetched = Fetched(url, current, status, headers, body, attempts=attempts, seconds=seconds)
        if fetched.ok:
            self._keep(fetched)
        return fetched


def site_fetcher(origin: str, per_second: float = 3.0, connections: int = 4) -> Fetcher:
    """A fetcher of one site (its origin, `https://host[:port]`) alone, cached nowhere: a
    worker's, its pages' validators kept by the crawl itself."""
    parts = urlsplit(origin)
    host = (parts.hostname or "").lower()
    port = parts.port
    return Fetcher(
        hosts={host},
        ports={80, 443, *([port] if port else [])},
        per_second=per_second,
        connections=connections,
    )


def check_public(url: str) -> None:
    """The guard's check of a URL a person gives, before anything is fetched: Refused
    (a ValueError) when it is no public http(s) URL."""
    parts = urlsplit(url)
    site_fetcher(f"{parts.scheme}://{parts.netloc}").check(url)
