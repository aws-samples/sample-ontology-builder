"""The web fetcher's guard against server-side request forgery (only public addresses,
checked again at every redirect, the connection made to the address checked), and its
manners: a pace, a User-Agent, retries on 429/5xx, a size bound, a cache asked with
ETag and Last-Modified.

A test server on this machine stands for the site: the names are resolved by a table
(no DNS), and the one address let through besides public ones is the server's own."""

import gzip
import ipaddress
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest

from adapters.web.fetcher import Fetcher, Refused, address_refusal


@pytest.mark.parametrize(
    ("address", "reason"),
    [
        ("10.0.0.5", "private"),
        ("172.16.3.4", "private"),
        ("192.168.1.1", "private"),
        ("127.0.0.1", "loopback"),
        ("0.0.0.0", "unspecified"),
        ("169.254.169.254", "metadata"),
        ("169.254.170.2", "metadata"),
        ("169.254.10.10", "link_local"),
        ("224.0.0.1", "multicast"),
        ("240.0.0.1", "reserved"),
        ("100.64.0.1", "not_global"),
        ("192.0.2.10", "private"),
        ("::1", "loopback"),
        ("::", "unspecified"),
        ("fe80::1", "link_local"),
        ("fc00::1", "private"),
        ("fd00:ec2::254", "metadata"),
        ("ff02::1", "multicast"),
        ("fec0::1", "private"),
        ("::ffff:10.0.0.1", "private"),
        ("::ffff:169.254.169.254", "metadata"),
        ("2002:a00:1::", "private"),
        ("2001:db8::1", "private"),
        ("93.184.216.34", None),
        ("2606:4700:4700::1111", None),
    ],
)
def test_only_public_addresses_are_let_through(address, reason):
    assert address_refusal(ipaddress.ip_address(address)) == reason


NAMES = {
    "docs.test": ["127.0.0.1"],
    "internal.test": ["10.0.0.5"],
    "meta.test": ["169.254.169.254"],
    "v6.test": ["::1"],
    "mixed.test": ["127.0.0.1", "10.1.2.3"],
}


def _resolve(host: str, port: int) -> list[str]:
    return NAMES.get(host, [host])


def _server_only(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str | None:
    """The real policy, but for the test server's own address."""
    if str(address) == "127.0.0.1":
        return None
    return address_refusal(address)


class _Site(BaseHTTPRequestHandler):
    routes: ClassVar[dict[str, tuple[int, dict[str, str], bytes]]] = {}
    seen: ClassVar[list[dict[str, str]]] = []
    failures: ClassVar[dict[str, int]] = {}

    def do_GET(self) -> None:
        self.seen.append({"path": self.path, **{k.lower(): v for k, v in self.headers.items()}})
        if self.failures.get(self.path, 0) > 0:
            self.failures[self.path] -= 1
            self.send_response(503)
            self.send_header("Retry-After", "1")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        status, headers, body = self.routes.get(self.path, (404, {}, b"missing"))
        if self.headers.get("If-None-Match") and self.headers["If-None-Match"] == headers.get(
            "ETag"
        ):
            status, body = 304, b""
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def site() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    _Site.routes, _Site.seen, _Site.failures = {}, [], {}
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield f"{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _fetcher(port: str, **kw: object) -> Fetcher:
    slept: list[float] = []
    fetcher = Fetcher(
        hosts={"docs.test", "internal.test", "meta.test", "v6.test", "mixed.test"},
        ports={int(port)},
        resolver=_resolve,
        refusal=_server_only,
        sleep=slept.append,
        **kw,  # type: ignore[arg-type]
    )
    fetcher.slept = slept  # type: ignore[attr-defined]
    return fetcher


def test_a_page_is_fetched_with_a_user_agent_naming_knoria(site):
    _Site.routes["/a/"] = (200, {"Content-Type": "text/html; charset=utf-8"}, "<p>é</p>".encode())
    got = _fetcher(site).get(f"http://docs.test:{site}/a/")
    assert got.ok and got.text() == "<p>é</p>"
    assert "Knoria" in _Site.seen[0]["user-agent"]
    assert _Site.seen[0]["host"] == f"docs.test:{site}"


@pytest.mark.parametrize(
    ("location", "why"),
    [
        ("http://internal.test:{port}/x", "private"),
        ("http://meta.test:{port}/latest/meta-data/", "metadata"),
        ("http://169.254.169.254:{port}/latest/meta-data/", "other_host"),
        ("http://v6.test:{port}/", "loopback"),
        ("http://elsewhere.example:{port}/", "other_host"),
        ("file:///etc/passwd", "scheme"),
        ("http://docs.test:1/", "port"),
    ],
)
def test_a_redirect_is_checked_again_and_refused_off_public_or_out_of_scope(site, location, why):
    _Site.routes["/go"] = (302, {"Location": location.format(port=site)}, b"")
    got = _fetcher(site).get(f"http://docs.test:{site}/go")
    assert not got.ok and got.error is not None and why in got.error
    # Nothing was asked of where it pointed.
    assert [s["path"] for s in _Site.seen] == ["/go"]


def test_a_name_with_any_private_address_is_refused_before_connecting(site):
    got = _fetcher(site).get(f"http://mixed.test:{site}/a/")
    assert got.error == "refused: private: mixed.test 10.1.2.3" and _Site.seen == []


def test_the_guard_refuses_what_is_no_public_web_url(site):
    fetcher = _fetcher(site)
    for url, why in [
        ("gopher://docs.test/", "scheme"),
        (f"http://user:pw@docs.test:{site}/", "credentials"),
        (f"http://[::1]:{site}/", "other_host"),
        (f"http://docs.test:{site}x/", "malformed"),
    ]:
        with pytest.raises(Refused, match=why):
            fetcher.check(url)


def test_the_real_resolver_s_answer_is_what_is_connected_to(site):
    """The address checked is the one connected to: no second lookup to rebind."""
    answers = iter([["127.0.0.1"], ["10.0.0.9"]])
    fetcher = _fetcher(site)
    fetcher.resolver = lambda host, port: next(answers)
    _Site.routes["/a/"] = (200, {}, b"ok")
    assert fetcher.get(f"http://docs.test:{site}/a/").ok
    second = fetcher.get(f"http://docs.test:{site}/a/")
    assert second.error is not None and "private" in second.error


def test_redirects_are_followed_within_bound(site):
    _Site.routes["/a"] = (301, {"Location": "/a/"}, b"")
    _Site.routes["/a/"] = (200, {}, b"page")
    got = _fetcher(site).get(f"http://docs.test:{site}/a")
    assert got.ok and got.final_url == f"http://docs.test:{site}/a/" and got.body == b"page"
    for i in range(10):
        _Site.routes[f"/loop{i}"] = (302, {"Location": f"/loop{i + 1}"}, b"")
    looped = _fetcher(site, max_redirects=3).get(f"http://docs.test:{site}/loop0")
    assert looped.error is not None and "too_many_redirects" in looped.error


def test_a_body_past_its_bound_is_refused_even_when_compressed(site):
    _Site.routes["/big"] = (200, {}, b"x" * 5000)
    assert "too_large" in str(
        _fetcher(site, max_bytes=1000).get(f"http://docs.test:{site}/big").error
    )
    packed = gzip.compress(b"y" * 50_000)
    _Site.routes["/bomb"] = (200, {"Content-Encoding": "gzip"}, packed)
    got = _fetcher(site, max_bytes=10_000).get(f"http://docs.test:{site}/bomb")
    assert len(packed) < 10_000 and "too_large" in str(got.error)


def test_429_and_5xx_are_retried_with_backoff_then_given_up(site):
    _Site.routes["/flaky"] = (200, {}, b"ok")
    _Site.failures["/flaky"] = 2
    fetcher = _fetcher(site, retries=3)
    got = fetcher.get(f"http://docs.test:{site}/flaky")
    assert got.ok and got.attempts == 3 and fetcher.counts.retries == 2
    assert fetcher.slept.count(1.0) == 2  # type: ignore[attr-defined]
    _Site.failures["/down"] = 9
    _Site.routes["/down"] = (200, {}, b"never")
    down = _fetcher(site, retries=2).get(f"http://docs.test:{site}/down")
    assert down.status == 503 and not down.ok


def test_a_second_fetch_asks_with_the_etag_and_takes_the_kept_body(site, tmp_path):
    _Site.routes["/p/"] = (
        200,
        {"ETag": '"v1"', "Last-Modified": "Wed, 01 Jan 2026 00:00:00 GMT"},
        b"body one",
    )
    first = _fetcher(site, cache_dir=tmp_path).get(f"http://docs.test:{site}/p/")
    again = _fetcher(site, cache_dir=tmp_path)
    second = again.get(f"http://docs.test:{site}/p/")
    assert first.ok and not first.from_cache
    assert second.ok and second.from_cache and second.body == b"body one"
    assert _Site.seen[1]["if-none-match"] == '"v1"'
    assert _Site.seen[1]["if-modified-since"] == "Wed, 01 Jan 2026 00:00:00 GMT"
    assert again.counts.not_modified == 1


def test_requests_to_a_host_are_paced(site):
    _Site.routes["/a/"] = (200, {}, b"ok")
    fetcher = _fetcher(site, per_second=2.0)
    fetcher.pace.sleep = lambda seconds: fetcher.slept.append(seconds)  # type: ignore[attr-defined]
    for _ in range(3):
        fetcher.get(f"http://docs.test:{site}/a/")
    waits = fetcher.slept  # type: ignore[attr-defined]
    # Each request a half second after the one before.
    assert len(waits) == 2 and 0.3 < waits[0] <= 0.5 and 0.8 < waits[1] <= 1.0


def test_a_cache_only_fetcher_asks_nothing(site, tmp_path):
    _Site.routes["/p/"] = (200, {"ETag": '"v1"'}, b"kept")
    assert _fetcher(site, cache_dir=tmp_path).get(f"http://docs.test:{site}/p/").ok
    offline = _fetcher(site, cache_dir=tmp_path, cache_only=True)
    assert offline.get(f"http://docs.test:{site}/p/").body == b"kept"
    assert offline.get(f"http://docs.test:{site}/q/").error == "not_cached"
    assert len(_Site.seen) == 1


def test_validators_kept_by_the_caller_ask_whether_a_page_changed(site):
    _Site.routes["/p/"] = (200, {"ETag": '"v1"'}, b"page")
    fetcher = _fetcher(site)
    first = fetcher.get(f"http://docs.test:{site}/p/")
    again = fetcher.get(f"http://docs.test:{site}/p/", validators={"etag": first.headers["etag"]})
    assert again.status == 304 and again.body == b"" and _Site.seen[1]["if-none-match"] == '"v1"'
