"""Real sockets/processes reproduce drip-fed responses and blocked DNS."""

import gzip
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from adapters import mcp_oauth_metadata as metadata


@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            try:
                if self.path == "/headers":
                    for byte in b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n":
                        self.wfile.write(bytes([byte]))
                        self.wfile.flush()
                        time.sleep(0.15)
                    return
                self.send_response(302 if self.path == "/redirect" else 200)
                self.send_header(
                    "Content-Type",
                    "text/html" if self.path == "/wrong-type" else "application/json",
                )
                if self.path == "/redirect":
                    self.send_header("Location", "/valid")
                if self.path == "/oversized":
                    self.send_header("Content-Length", "65537")
                if self.path == "/compressed":
                    self.send_header("Content-Encoding", "gzip")
                self.end_headers()
                if self.path == "/body":
                    for _ in range(200):
                        self.wfile.write(b" ")
                        self.wfile.flush()
                        time.sleep(0.05)
                elif self.path == "/array":
                    self.wfile.write(b"[]")
                elif self.path == "/compressed":
                    self.wfile.write(gzip.compress(b" " * 100000))
                else:
                    self.wfile.write(b'{"client_id":"https://client.example/metadata"}')
            except BrokenPipeError, ConnectionResetError:
                pass

        def log_message(self, *_):
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    yield http.server_port
    http.shutdown()
    http.server_close()
    thread.join()


def worker(monkeypatch, tmp_path, code):
    pid = tmp_path / "worker.pid"
    run = subprocess.run
    source = (
        "import json,os,sys,time\n"
        "from adapters import mcp_oauth_metadata as m\n"
        f"open({str(pid)!r}, 'w').write(str(os.getpid()))\n"
        + code
        + "\nprint(json.dumps(m._fetch(sys.stdin.read())))"
    )

    def isolated(_args, **kwargs):
        return run([sys.executable, "-c", source], **kwargs)

    monkeypatch.setattr(metadata.subprocess, "run", isolated)
    return pid


def local_transport(port, path):
    # Only the fixture's transport bypasses private-address rejection, to reach its
    # loopback server. Production uses the unchanged DNS-pinned SSRF guard.
    return f"""
from adapters.web.fetcher import Fetcher
def fixture_fetcher(**kwargs):
    f=Fetcher(hosts={{'127.0.0.1'}},ports={{{port}}},refusal=lambda _:None,
              timeout=2,retries=0,max_redirects=0,max_bytes=65536,per_second=0)
    get=f.get
    f.get=lambda _:get('http://127.0.0.1:{port}/{path}')
    return f
m.Fetcher=fixture_fetcher
"""


@pytest.mark.parametrize("phase", ["dns", "headers", "body"])
def test_deadline_kills_and_reaps_the_fetch_during_every_blocking_phase(
    monkeypatch, tmp_path, server, phase
):
    code = (
        "import socket\nsocket.getaddrinfo=lambda *a,**kw:time.sleep(30)"
        if phase == "dns"
        else local_transport(server, phase)
    )
    pid = worker(monkeypatch, tmp_path, code)
    started = time.monotonic()
    with pytest.raises(ValueError, match="deadline"):
        metadata.fetch_client_metadata("https://client.example/metadata")
    assert time.monotonic() - started < 3.5
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text()), 0)


def test_complete_json_response_is_returned_from_the_isolated_worker(monkeypatch, tmp_path, server):
    worker(monkeypatch, tmp_path, local_transport(server, "valid"))
    assert metadata.fetch_client_metadata("https://client.example/metadata") == {
        "client_id": "https://client.example/metadata"
    }


@pytest.mark.parametrize("path", ["redirect", "wrong-type", "oversized", "compressed", "array"])
def test_metadata_transport_rejects_unsafe_or_invalid_responses(
    monkeypatch, tmp_path, server, path
):
    worker(monkeypatch, tmp_path, local_transport(server, path))
    with pytest.raises(ValueError):
        metadata.fetch_client_metadata("https://client.example/metadata")


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/metadata",
        "https://169.254.169.254/latest",
        "https://[::1]/metadata",
        "http://client.example/metadata",
        "https://client.example/",
        "https://client.example/metadata?secret=1",
        "https://user:password@client.example/metadata",
    ],
)
def test_public_entrypoint_rejects_private_or_unsupported_metadata_urls(url):
    with pytest.raises(ValueError):
        metadata.fetch_client_metadata(url)
