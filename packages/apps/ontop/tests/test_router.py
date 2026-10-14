"""The router serves the knowledge version a caller names, one of the project's own and
not discarded, each in a process and a folder of its own."""

import importlib.util
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROUTER = Path(__file__).resolve().parents[1] / "router.py"


@pytest.fixture
def router(monkeypatch, tmp_path):
    monkeypatch.setenv("KNORIA_TABLE_NAME", "t")
    monkeypatch.setenv("KNORIA_ARTIFACT_BUCKET", "b")
    monkeypatch.setenv("KNORIA_KNOWLEDGE_DIR", str(tmp_path))
    monkeypatch.setenv("KNORIA_ONTOP_PROCESSES", "2")
    spec = importlib.util.spec_from_file_location("router_under_test", ROUTER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Process:
    def __init__(self):
        self.stopped = False

    def poll(self):
        return 0 if self.stopped else None

    def terminate(self):
        self.stopped = True

    def wait(self, timeout=None):
        return 0


def records(router, monkeypatch, versions: dict[int, str], active: int):
    """The project's version records as DynamoDB holds them."""

    def item(project, sk, query):
        if sk == "KNOWLEDGE#active":
            return str(active)
        number = int(sk.removeprefix("KNOWLEDGE#v"))
        status = versions.get(number)
        return json.dumps({"version": number, "status": status}) if status else ""

    monkeypatch.setattr(router, "_item", item)


def starts(router, monkeypatch, tmp_path) -> list[tuple[str, int]]:
    started: list[tuple[str, int]] = []

    def start(project, version):
        reservation = router.ports.acquire()
        folder = tmp_path / project / f"v{version:04d}-{reservation.port}-{reservation.generation}"
        folder.mkdir(parents=True)
        started.append((project, version))
        return router.Served(project, version, reservation, Process())

    monkeypatch.setattr(router, "start", start)
    return started


def test_the_version_asked_is_served_a_candidate_too(router, monkeypatch, tmp_path):
    records(router, monkeypatch, {3: "published", 4: "candidate"}, active=3)
    started = starts(router, monkeypatch, tmp_path)
    with router.endpoint("p", 4) as target:
        assert target.version == 4
    with router.endpoint("p") as target:
        assert target.version == 3
    with router.endpoint("p", 4) as target:
        assert target.version == 4
    assert started == [("p", 4), ("p", 3)]


def test_a_discarded_or_unknown_version_is_not_served(router, monkeypatch, tmp_path):
    records(router, monkeypatch, {3: "published", 5: "discarded"}, active=3)
    started = starts(router, monkeypatch, tmp_path)
    for version in (5, 9):
        with pytest.raises(LookupError), router.endpoint("p", version):
            pass
    assert started == []


def test_the_longest_unused_goes_with_its_own_folder_alone(router, monkeypatch, tmp_path):
    records(router, monkeypatch, {1: "published", 2: "published", 3: "candidate"}, active=1)
    starts(router, monkeypatch, tmp_path)
    with router.endpoint("p", 1) as first:
        pass
    with router.endpoint("p", 2):
        pass
    with router.endpoint("p", 3):
        pass  # a third, past two at most: the first goes
    assert first.process.stopped
    assert sorted(v for _, v in router.served) == [2, 3]
    folders = sorted(p.name for p in (tmp_path / "p").iterdir())
    assert len(folders) == 2 and not any(f.startswith("v0001-") for f in folders)


def test_ports_are_reused_across_more_starts_than_the_port_range(router, monkeypatch, tmp_path):
    monkeypatch.setattr(router, "check_version", lambda *_: None)
    starts(router, monkeypatch, tmp_path)
    for version in range(1, 1100):
        with router.endpoint("p", version):
            pass
    assert len(router.ports.used) == router.MOST
    assert len({s.port for s in router.served.values()}) == router.MOST


@pytest.mark.parametrize("stage", ["download", "spawn", "listen"])
def test_a_failed_start_returns_its_port_and_reaps_a_started_process(
    router, monkeypatch, tmp_path, stage
):
    process = Process()

    def run(*args, **kwargs):
        if stage == "download":
            raise RuntimeError("download failed")

    def popen(*args, **kwargs):
        if stage == "spawn":
            raise RuntimeError("spawn failed")
        return process

    monkeypatch.setattr(router.subprocess, "run", run)
    monkeypatch.setattr(router.subprocess, "Popen", popen)
    monkeypatch.setattr(
        router,
        "wait_until_listening",
        lambda *_: (_ for _ in ()).throw(RuntimeError("listen failed")),
    )
    with pytest.raises(RuntimeError):
        router.start("p", 1)
    assert router.ports.used == {}
    assert router.ports.acquire().port == 8101
    assert not list((tmp_path / "p").iterdir())
    if stage == "listen":
        assert process.stopped


def test_killed_process_is_reaped_before_its_port_can_be_reused(router, monkeypatch):
    reservation = router.ports.acquire()
    port = reservation.port
    process = Process()
    calls = []

    def wait(timeout):
        calls.append("wait")
        assert port in router.ports.used
        if len(calls) == 1:
            raise router.subprocess.TimeoutExpired("ontop", timeout)

    monkeypatch.setattr(process, "wait", wait)
    monkeypatch.setattr(process, "kill", lambda: calls.append("kill"), raising=False)
    router.stop(router.Served("p", 1, reservation, process))
    assert calls == ["wait", "kill", "wait"]
    assert router.ports.acquire().port == port


@pytest.mark.parametrize("backend_status", [200, 400])
def test_inflight_http_request_keeps_its_engine_through_forwarding_and_body_read(
    router, monkeypatch, tmp_path, backend_status
):
    monkeypatch.setattr(router, "check_version", lambda *_: None)
    starts(router, monkeypatch, tmp_path)
    forwarded, continue_forward = threading.Event(), threading.Event()
    reading, continue_read = threading.Event(), threading.Event()
    observed = []

    class Response:
        status = 200
        closed = False

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def close(self):
            self.closed = True

        def read(self):
            reading.set()
            assert continue_read.wait(10)
            assert router.served["p", 1].leases == 1
            return b"engine v1"

    def forward(request, **kwargs):
        port = urllib.parse.urlparse(request.full_url).port
        forwarded.set()
        assert continue_forward.wait(10)
        engine = next(s for s in router.served.values() if s.port == port)
        observed.append(engine.version)
        if backend_status != 200:
            raise urllib.error.HTTPError(
                request.full_url, backend_status, "refused", {}, Response()
            )
        return Response()

    monkeypatch.setattr(router.urllib.request, "urlopen", forward)
    server = ThreadingHTTPServer(("127.0.0.1", 0), router.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def call():
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=15)
        try:
            connection.request("POST", "/ontop/reformulate", "project=p&version=1&query=q")
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(call)
            try:
                assert forwarded.wait(5)
                first = router.served["p", 1]
                for version in range(2, 7):
                    with router.endpoint("p", version):
                        pass
                assert not first.process.stopped
                continue_forward.set()
                assert reading.wait(5)
                for version in range(7, 10):
                    with router.endpoint("p", version):
                        pass
                assert first.leases == 1 and not first.process.stopped
            finally:
                continue_forward.set()
                continue_read.set()
            assert result.result(timeout=10) == (backend_status, b"engine v1")
        assert observed == [1] and first.leases == 0
    finally:
        continue_forward.set()
        continue_read.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_duplicate_stop_and_old_generation_cannot_free_new_engine_port(
    router, monkeypatch, tmp_path
):
    starts(router, monkeypatch, tmp_path)
    old = router.start("p", 1)
    entered, finish = threading.Event(), threading.Event()
    calls = []

    def wait(timeout):
        calls.append("wait")
        entered.set()
        assert finish.wait(5)

    monkeypatch.setattr(old.process, "wait", wait)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(router.stop, old)
        assert entered.wait(5)
        second = pool.submit(router.stop, old)
        finish.set()
        first.result(timeout=5)
        second.result(timeout=5)
    fresh = router.start("p", 1)
    assert fresh.port == old.port and fresh.reservation != old.reservation
    router.stop(old)
    router.ports.release(old.reservation)
    assert router.ports.used[fresh.port] == fresh.reservation
    assert Path(fresh.folder).is_dir() and not fresh.process.stopped
    assert calls == ["wait"]


def test_all_engines_leased_refuses_new_version_and_exception_releases_lease(
    router, monkeypatch, tmp_path
):
    monkeypatch.setattr(router, "check_version", lambda *_: None)
    starts(router, monkeypatch, tmp_path)
    with pytest.raises(ValueError), router.endpoint("p", 1) as first:
        with router.endpoint("p", 2), pytest.raises(router.EngineBusy), router.endpoint("p", 3):
            pass
        raise ValueError("request failed")
    assert first.leases == 0
    with router.endpoint("p", 3):
        assert len(router.served) == 2


@pytest.mark.parametrize(
    ("form", "status"),
    [
        ({"project": "p", "query": "q", "version": "../../x"}, 400),
        ({"project": "p", "query": "q", "version": "-1"}, 400),
        ({"project": "p", "query": "q", "version": "٣"}, 400),  # a digit, not ASCII
        ({"project": "../p", "query": "q"}, 400),
        ({"project": "p", "query": "q", "version": "4"}, 200),
    ],
)
def test_a_version_is_a_number_and_a_project_an_id(router, monkeypatch, form, status):
    asked = []

    def endpoint(project, version=None):
        asked.append((project, version))
        raise LookupError("stop here")

    monkeypatch.setattr(router, "endpoint", endpoint)
    server = ThreadingHTTPServer(("127.0.0.1", 0), router.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}/ontop/reformulate",
            data=urllib.parse.urlencode(form).encode(),
        )
        try:
            urllib.request.urlopen(request, timeout=5)
            got = 200
        except urllib.error.HTTPError as error:
            got = error.code
    finally:
        server.shutdown()
    if status == 400:
        assert (got, asked) == (400, [])
    else:
        # Reached the endpoint with the version as a number (which then refused).
        assert (got, asked) == (502, [("p", 4)])
