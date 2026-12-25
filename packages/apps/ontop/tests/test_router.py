"""The router serves the knowledge version a caller names, one of the project's own and
not discarded, each in a process and a folder of its own."""

import importlib.util
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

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

    def item(project, sk, query, deadline=None):
        if sk == "KNOWLEDGE#active":
            return str(active)
        number = int(sk.removeprefix("KNOWLEDGE#v"))
        status = versions.get(number)
        return json.dumps({"version": number, "status": status}) if status else ""

    monkeypatch.setattr(router, "_item", item)


def starts(router, monkeypatch, tmp_path, *, ready=True) -> list[tuple[str, int]]:
    started: list[tuple[str, int]] = []

    def start(project, version, deadline=None):
        reservation = router.ports.acquire()
        folder = tmp_path / f"engine-{reservation.generation}"
        folder.mkdir()
        started.append((project, version))
        served = router.Served(project, version, reservation, Process(), str(folder))
        served.ready = ready
        return served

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


def test_each_engine_downloads_its_projects_version_to_a_private_directory(
    router, monkeypatch, tmp_path
):
    records(router, monkeypatch, {4: "published"}, active=4)

    def download(command, **kwargs):
        source, destination = command[-2:]
        Path(destination).write_text(source)

    monkeypatch.setattr(router.subprocess, "run", download)
    monkeypatch.setattr(router.subprocess, "Popen", lambda *_args, **_kwargs: Process())
    monkeypatch.setattr(router, "wait_until_listening", lambda *_args: None)
    with router.endpoint("north", 4) as north, router.endpoint("south", 4) as south:
        assert north.folder != south.folder
        for engine in (north, south):
            folder = Path(engine.folder)
            assert folder.parent == tmp_path
            assert folder.stat().st_mode & 0o077 == 0
            for name in router.FILES:
                assert (folder / name).read_text() == (
                    f"s3://b/projects/{engine.project}/knowledge/v0004/{name}"
                )
            assert (folder / "ontop.properties").read_text() == router.PROPERTIES
    router.stop(north)
    assert set(tmp_path.iterdir()) == {Path(south.folder)}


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
    with router.endpoint("p", 2) as second:
        pass
    with router.endpoint("p", 3) as third:
        pass  # a third, past two at most: the first goes
    assert first.process.stopped
    assert sorted(v for _, v in router.served) == [2, 3]
    assert set(tmp_path.iterdir()) == {Path(second.folder), Path(third.folder)}


def test_ports_are_reused_across_more_starts_than_the_port_range(router, monkeypatch, tmp_path):
    monkeypatch.setattr(router, "check_version", lambda *_: None)
    starts(router, monkeypatch, tmp_path)
    for version in range(1, 1100):
        with router.endpoint("p", version):
            pass
    assert len(router.ports.used) == router.MOST
    assert len({s.port for s in router.served.values()}) == router.MOST


@pytest.mark.parametrize("stage", ["directory", "download", "spawn", "listen"])
def test_a_failed_start_returns_its_port_and_reaps_a_started_process(
    router, monkeypatch, tmp_path, stage
):
    reaped = threading.Event()
    original_release = router.ports.release

    def release(reservation):
        original_release(reservation)
        reaped.set()

    monkeypatch.setattr(router.ports, "release", release)
    process = Process()

    def no_space(*args, **kwargs):
        raise OSError("no space for engine directory")

    if stage == "directory":
        monkeypatch.setattr(router.tempfile, "mkdtemp", no_space)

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
    with pytest.raises(OSError if stage == "directory" else RuntimeError):
        router.start("p", 1)
    assert reaped.wait(1)
    assert router.ports.used == {}
    assert router.ports.acquire().port == 8101
    assert not list(tmp_path.iterdir())
    if stage == "listen":
        assert process.stopped


def test_killed_process_is_reaped_before_its_port_can_be_reused(router, monkeypatch, tmp_path):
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
    router.stop(router.Served("p", 1, reservation, process, str(tmp_path / "engine")))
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

    def forward(target, query, deadline):
        forwarded.set()
        assert continue_forward.wait(10)
        engine = next(s for s in router.served.values() if s.port == target.port)
        observed.append(engine.version)
        reading.set()
        assert continue_read.wait(10)
        assert router.served["p", 1].leases == 1
        return backend_status, b"engine v1"

    monkeypatch.setattr(router, "forward", forward)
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

    def endpoint(project, version=None, *args):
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


@contextmanager
def api(router):
    server = ThreadingHTTPServer(("127.0.0.1", 0), router.Handler)
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
    thread.start()

    def call(path, **form):
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            connection.request("POST", path, urllib.parse.urlencode(form))
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    try:
        yield call
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def reapers(router, monkeypatch):
    found = []
    original = threading.Thread

    def thread(*args, **kwargs):
        result = original(*args, **kwargs)
        if kwargs.get("name") == "ontop-reaper":
            found.append(result)
        return result

    monkeypatch.setattr(router.threading, "Thread", thread)
    return found


def finished(threads):
    for thread in threads:
        thread.join(timeout=2)
        assert not thread.is_alive()


def test_prepare_initializes_the_exact_version_once_without_counting_a_translation(
    router, monkeypatch, tmp_path
):
    records(router, monkeypatch, {3: "published", 4: "candidate"}, active=3)
    started = starts(router, monkeypatch, tmp_path, ready=False)
    calls, logs = [], []

    def forward(target, query, deadline):
        calls.append((target.project, target.version, query))
        return 200, b"constant reformulation" if query == router.READY_QUERY else b"real SQL"

    monkeypatch.setattr(router, "forward", forward)
    monkeypatch.setattr(router, "log", logs.append)
    with api(router) as call:
        status, body = call("/ontop/prepare", project="p", version="4")
        assert status == 200
        assert json.loads(body) == {"ready": True, "project_id": "p", "version": 4, "reused": False}
        target = router.served["p", 4]
        assert target.ready and target.leases == 0 and target.requests == 0
        _, body = call("/ontop/prepare", project="p", version="4")
        assert json.loads(body)["reused"] is True
        assert call("/ontop/reformulate", project="p", version="4", query="real query") == (
            200,
            b"real SQL",
        )
    assert started == [("p", 4)]
    assert calls == [("p", 4, router.READY_QUERY), ("p", 4, "real query")]
    assert target.requests == 1
    events = [json.loads(line) for line in logs if line.startswith("{")]
    assert [e["phase"] for e in events] == ["prepare", "prepare", "translate"]
    assert [e["cold"] for e in events] == [True, False, False]
    assert all("real query" not in line for line in logs)


@pytest.mark.parametrize(
    ("path", "form"),
    [
        ("/ontop/prepare", {"project": "p"}),
        ("/ontop/prepare", {"project": "../p", "version": "1"}),
        ("/ontop/prepare", {"project": "p", "version": "0"}),
        ("/ontop/prepare", {"project": "p", "version": "1", "timeout_s": "91"}),
        ("/ontop/prepare", {"project": "p", "version": "1", "timeout_s": "nan"}),
        ("/ontop/prepare", {"project": "p", "version": "1", "timeout_s": "inf"}),
        ("/ontop/prepare", {"project": "p", "version": "1", "timeout_s": ""}),
        ("/ontop/prepare", {"project": "p", "version": "1", "timeout_s": "abc"}),
        ("/ontop/prepare", {"project": "p", "version": "1", "timeout_s": "0"}),
        ("/ontop/prepare", {"project": "p", "version": "1", "timeout_s": "-1"}),
        ("/ontop/reformulate", {"project": "p", "query": "q", "timeout_s": "56"}),
    ],
)
def test_invalid_prepare_identity_or_budget_does_not_acquire_an_engine(
    router, monkeypatch, path, form
):
    monkeypatch.setattr(
        router, "_acquire", lambda *_: pytest.fail("invalid request reached the engine pool")
    )
    with api(router) as call:
        assert call(path, **form)[0] == 400


def test_prepare_still_checks_version_status_on_a_cached_ready_engine(
    router, monkeypatch, tmp_path
):
    versions = {4: "candidate"}
    records(router, monkeypatch, versions, active=4)
    starts(router, monkeypatch, tmp_path)
    with api(router) as call:
        assert call("/ontop/prepare", project="p", version="4")[0] == 200
        versions[4] = "discarded"
        assert call("/ontop/prepare", project="p", version="4")[0] == 502
    assert router.served["p", 4].leases == 0


def test_a_bad_user_query_does_not_discard_the_successfully_prepared_repository(
    router, monkeypatch, tmp_path
):
    monkeypatch.setattr(router, "check_version", lambda *_: None)
    started = starts(router, monkeypatch, tmp_path, ready=False)
    calls = []

    def forward(target, query, deadline):
        calls.append(query)
        return (400, b"invalid query") if query == "bad" else (200, b"SQL")

    monkeypatch.setattr(router, "forward", forward)
    with api(router) as call:
        assert call("/ontop/reformulate", project="p", version="1", query="bad")[0] == 400
        assert call("/ontop/reformulate", project="p", version="1", query="good") == (200, b"SQL")
    assert calls == [router.READY_QUERY, "bad", "good"]
    assert started == [("p", 1)]
    assert router.served["p", 1].ready and not router.served["p", 1].retired


def test_normal_translation_uses_its_callers_budget_after_version_lookup(
    router, monkeypatch, tmp_path
):
    clock = Clock()
    monkeypatch.setattr(router.time, "monotonic", clock)
    starts(router, monkeypatch, tmp_path)
    observed = []

    def check(*_):
        clock.now += 7

    def forward(target, query, deadline):
        observed.append((query, deadline.left()))
        return 200, b"SQL"

    monkeypatch.setattr(router, "check_version", check)
    monkeypatch.setattr(router, "forward", forward)
    with api(router) as call:
        assert call(
            "/ontop/reformulate", project="p", version="1", query="real", timeout_s="25"
        ) == (200, b"SQL")
    assert observed == [("real", 18)]


def test_prepare_and_translation_share_initialization_and_keep_the_engine_leased(
    router, monkeypatch, tmp_path
):
    monkeypatch.setattr(router, "check_version", lambda *_: None)
    started = starts(router, monkeypatch, tmp_path, ready=False)
    initializing, allow_ready, joined = threading.Event(), threading.Event(), threading.Event()
    calls = []
    acquire = router._acquire

    def observed_acquire(*args):
        target = acquire(*args)
        if target.version == 1 and target.leases == 2:
            joined.set()
        return target

    def forward(target, query, deadline):
        calls.append(query)
        if query == router.READY_QUERY:
            initializing.set()
            assert allow_ready.wait(5)
        else:
            assert target.ready
        return 200, b"SQL"

    monkeypatch.setattr(router, "_acquire", observed_acquire)
    monkeypatch.setattr(router, "forward", forward)
    with api(router) as call, ThreadPoolExecutor(max_workers=2) as pool:
        preparation = pool.submit(call, "/ontop/prepare", project="p", version="1")
        assert initializing.wait(2)
        translation = pool.submit(
            call, "/ontop/reformulate", project="p", version="1", query="real query"
        )
        try:
            assert joined.wait(2)
            target = router.served["p", 1]
            assert not target.ready and not translation.done()
            # A preparation's engine remains pinned while idle versions churn.
            for version in range(2, 6):
                with router.endpoint("p", version):
                    pass
            assert not target.process.stopped
        finally:
            allow_ready.set()
        assert preparation.result(timeout=2)[0] == 200
        assert translation.result(timeout=2) == (200, b"SQL")
    assert started.count(("p", 1)) == 1
    assert calls == [router.READY_QUERY, "real query"]
    assert target.ready and target.requests == 1 and target.leases == 0


def test_a_waiter_timeout_cannot_retire_the_engine_another_request_is_initializing(
    router, monkeypatch, tmp_path
):
    monkeypatch.setattr(router, "check_version", lambda *_: None)
    starts(router, monkeypatch, tmp_path, ready=False)
    entered, complete = threading.Event(), threading.Event()

    def forward(*_):
        entered.set()
        assert complete.wait(5)
        return 200, b"ready"

    monkeypatch.setattr(router, "forward", forward)

    def prepare():
        with router.endpoint("p", 1) as target:
            return router.ensure_ready(target, router.Deadline.after(5))

    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(prepare)
        assert entered.wait(2)
        target = router.served["p", 1]
        try:
            with pytest.raises(TimeoutError), router.endpoint("p", 1) as same:
                router.ensure_ready(same, router.Deadline.after(0.01))
            assert not target.retired and not target.process.stopped and target.leases == 1
        finally:
            complete.set()
        assert first.result(timeout=2) is False
    assert target.ready and target.leases == 0


def test_failed_initialization_is_reaped_only_after_all_existing_leases_finish(
    router, monkeypatch, tmp_path
):
    monkeypatch.setattr(router, "check_version", lambda *_: None)
    starts(router, monkeypatch, tmp_path, ready=False)
    pending = reapers(router, monkeypatch)
    monkeypatch.setattr(router, "forward", lambda *_: (500, b"private mapping details"))
    with router.endpoint("p", 1) as target:
        with pytest.raises(RuntimeError, match="HTTP 500"), router.endpoint("p", 1) as same:
            router.ensure_ready(same, router.Deadline.after(5))
        assert target.retired and not target.ready and not target.process.stopped
        assert target.leases == 1 and not pending
    finished(pending)
    assert target.process.stopped and target.stopped
    assert ("p", 1) not in router.served
    assert target.port not in router.ports.used
    assert not Path(target.folder).exists()


def test_expired_prepare_is_never_marked_ready_and_does_not_echo_probe_failure(
    router, monkeypatch, tmp_path
):
    monkeypatch.setattr(router, "check_version", lambda *_: None)
    starts(router, monkeypatch, tmp_path, ready=False)
    pending = reapers(router, monkeypatch)
    monkeypatch.setattr(router, "forward", lambda *_: (500, b"private mapping details"))
    with api(router) as call:
        status, body = call("/ontop/prepare", project="p", version="1")
    finished(pending)
    assert status == 502 and b"private mapping details" not in body
    assert not router.served and not router.ports.used


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_a_prepare_budget_covers_its_lookup_and_queue_and_the_engine_times_its_own_start(
    router, monkeypatch
):
    clock = Clock()
    monkeypatch.setattr(router.time, "monotonic", clock)
    calls = []

    class Starting:
        def acquire(self, *, timeout):
            calls.append(("queue", timeout))
            clock.now += 10
            return True

        def release(self):
            pass

    def run(command, **kwargs):
        kind = "version" if command[1] == "dynamodb" else "copy"
        calls.append((kind, kwargs["timeout"]))
        clock.now += 5 if kind == "version" else 10
        return SimpleNamespace(stdout='{"status":"published"}')

    def listen(port, process, deadline):
        calls.append(("listen", deadline.left()))
        clock.now += 10

    def forward(target, query, deadline):
        assert query == router.READY_QUERY
        calls.append(("probe", deadline.left()))
        clock.now += 20
        return 200, b"ready"

    monkeypatch.setattr(router, "starting", Starting())
    monkeypatch.setattr(router.subprocess, "run", run)
    monkeypatch.setattr(router.subprocess, "Popen", lambda *_args, **_kw: Process())
    monkeypatch.setattr(router, "wait_until_listening", listen)
    monkeypatch.setattr(router, "forward", forward)
    deadline = router.request_budget({}, True)
    with router.endpoint("p", 1, deadline, "prepare") as target:
        assert router.ensure_ready(target, deadline) is False
    # The start's download and listen count from its own START_SECONDS, the first
    # initialization from INITIALIZE_SECONDS; the caller's 85 s go on throughout.
    assert calls == [
        ("version", 85),
        ("queue", 80),
        ("copy", 90),
        ("copy", 80),
        ("copy", 70),
        ("listen", 60),
        ("probe", 85),
    ]
    assert deadline.left() == 10
    assert target.ready


def booting(router, monkeypatch, clock, *, boot_seconds, probe_seconds=0, probe_status=200):
    """A real start (download, spawn, listen) and probe, each taking `clock` time."""
    spawned, probes = [], []

    def run(command, **kwargs):
        clock.now += boot_seconds / 4

    def listen(port, process, deadline):
        clock.now += boot_seconds / 4
        deadline.left()

    def forward(target, query, deadline):
        assert query == router.READY_QUERY
        probes.append(target)
        clock.now += probe_seconds
        deadline.left()
        return probe_status, b"ready"

    def popen(*_args, **_kwargs):
        spawned.append(Process())
        return spawned[-1]

    monkeypatch.setattr(router.time, "monotonic", clock)
    monkeypatch.setattr(router, "check_version", lambda *_: None)
    monkeypatch.setattr(router.subprocess, "run", run)
    monkeypatch.setattr(router.subprocess, "Popen", popen)
    monkeypatch.setattr(router, "wait_until_listening", listen)
    monkeypatch.setattr(router, "forward", forward)
    return spawned, probes


def prepared(router, deadline):
    with router.endpoint("p", 1, deadline, "prepare") as target:
        return target, router.ensure_ready(target, deadline)


def test_a_caller_that_gives_up_mid_boot_leaves_the_booted_engine_to_the_next(router, monkeypatch):
    # 2026-12-03: questions of more projects than engines at once. A boot of 10 to 35 s
    # behind other starts outlived its prepare's budget and was killed, and the next
    # question of that project booted it again: every such question said "mapping
    # preparation was not confirmed" while the version itself was fine.
    clock = Clock()
    spawned, probes = booting(router, monkeypatch, clock, boot_seconds=20)
    with pytest.raises(TimeoutError):
        prepared(router, router.Deadline.after(10))
    engine = router.served["p", 1]
    assert len(spawned) == 1 and not spawned[0].stopped
    assert not engine.retired and not engine.ready and engine.leases == 0
    assert router.ports.used == {engine.port: engine.reservation}
    target, reused = prepared(router, router.Deadline.after(85))
    assert target is engine and reused is False and engine.ready
    assert len(spawned) == 1 and probes == [engine]


def test_a_caller_that_gives_up_mid_initialization_leaves_the_engine_initialized(
    router, monkeypatch
):
    clock = Clock()
    spawned, probes = booting(router, monkeypatch, clock, boot_seconds=4, probe_seconds=20)
    with pytest.raises(TimeoutError):
        prepared(router, router.Deadline.after(10))
    engine = router.served["p", 1]
    assert engine.ready and not engine.retired and not spawned[0].stopped
    assert prepared(router, router.Deadline.after(85)) == (engine, True)
    assert len(spawned) == 1 and probes == [engine]


def test_an_initialization_beyond_the_engines_own_time_retires_it(router, monkeypatch):
    clock = Clock()
    pending = reapers(router, monkeypatch)
    spawned, _ = booting(
        router, monkeypatch, clock, boot_seconds=4, probe_seconds=router.INITIALIZE_SECONDS + 1
    )
    with pytest.raises(TimeoutError):
        prepared(router, router.Deadline.after(200))
    finished(pending)
    assert spawned[0].stopped and not router.served and not router.ports.used


def test_a_boot_beyond_the_engines_own_time_is_reaped(router, monkeypatch):
    clock = Clock()
    pending = reapers(router, monkeypatch)
    spawned, probes = booting(router, monkeypatch, clock, boot_seconds=router.START_SECONDS + 4)
    with pytest.raises(TimeoutError):
        prepared(router, router.Deadline.after(200))
    finished(pending)
    assert spawned[0].stopped and not probes and not router.served and not router.ports.used


def test_startup_lock_wait_respects_the_budget_before_reserving_capacity(router, monkeypatch):
    calls = []

    class BusyLock:
        def acquire(self, *, timeout):
            calls.append(timeout)
            return False

        def release(self):
            pytest.fail("an unacquired lock was released")

    monkeypatch.setattr(router, "starting", BusyLock())
    with pytest.raises(TimeoutError):
        router._acquire("p", 1, router.Deadline.after(0.1))
    assert 0 < calls[0] <= 0.1
    assert not router.served and not router.ports.used


def test_a_download_that_uses_the_budget_never_spawns_and_releases_its_reservation(
    router, monkeypatch, tmp_path
):
    clock = Clock()
    monkeypatch.setattr(router.time, "monotonic", clock)

    def download(*_args, **kwargs):
        assert kwargs["timeout"] == 5
        clock.now += 5

    monkeypatch.setattr(router.subprocess, "run", download)
    monkeypatch.setattr(
        router.subprocess, "Popen", lambda *_a, **_kw: pytest.fail("expired download spawned JVM")
    )
    with pytest.raises(TimeoutError):
        router.start("p", 1, router.Deadline.after(5))
    assert not router.ports.used
    assert not list(tmp_path.iterdir())


def test_shutdown_beyond_a_request_deadline_keeps_capacity_until_reaped(
    router, monkeypatch, tmp_path
):
    monkeypatch.setattr(router, "MOST", 1)
    pending = reapers(router, monkeypatch)
    started = threading.Event()
    finish = threading.Event()
    reservation = router.ports.acquire()

    class SlowProcess(Process):
        def wait(self, timeout=None):
            if threading.current_thread().name == "ontop-reaper":
                started.set()
                assert finish.wait(2)
            else:
                raise router.subprocess.TimeoutExpired("ontop", timeout)

        def kill(self):
            self.stopped = True

    old = router.Served("p", 1, reservation, SlowProcess(), str(tmp_path / "engine"))
    Path(old.folder).mkdir(parents=True)
    router.served["p", 1] = old
    with pytest.raises(router.subprocess.TimeoutExpired):
        router.stop(old, router.Deadline.after(1))
    assert started.wait(1)
    try:
        assert old.port in router.ports.used and Path(old.folder).exists()
        with pytest.raises(router.EngineBusy):
            router.ports.acquire()
    finally:
        finish.set()
    finished(pending)
    assert old.stopped and not router.ports.used and not Path(old.folder).exists()
    assert len(pending) == 1


def test_a_failed_start_reaps_its_own_generation_without_removing_a_newer_engine(
    router, monkeypatch, tmp_path
):
    pending = reapers(router, monkeypatch)
    waiting, finish = threading.Event(), threading.Event()

    class SlowProcess(Process):
        def wait(self, timeout=None):
            waiting.set()
            assert finish.wait(2)

    monkeypatch.setattr(router.subprocess, "run", lambda *_args, **_kw: None)
    monkeypatch.setattr(router.subprocess, "Popen", lambda *_args, **_kw: SlowProcess())
    monkeypatch.setattr(
        router,
        "wait_until_listening",
        lambda *_args: (_ for _ in ()).throw(TimeoutError("listen expired")),
    )
    with pytest.raises(TimeoutError):
        router.start("p", 1, router.Deadline.after(5))
    assert waiting.wait(1)
    try:
        starts(router, monkeypatch, tmp_path)
        newer = router._acquire("p", 1)
        newer.leases -= 1
        assert len(router.ports.used) == 2
    finally:
        finish.set()
    finished(pending)
    assert router.served["p", 1] is newer and Path(newer.folder).is_dir()
    assert not newer.process.stopped and router.ports.used == {newer.port: newer.reservation}


def test_forward_deadline_interrupts_a_body_read_on_only_its_own_socket(router, monkeypatch):
    events = []
    timers = []

    class Peer:
        def settimeout(self, timeout):
            events.append(("timeout", timeout))

        def shutdown(self, direction):
            events.append(("shutdown", direction))

    class Timer:
        def __init__(self, timeout, callback):
            self.callback = callback
            timers.append(self)
            events.append(("timer", timeout))

        def start(self):
            pass

        def cancel(self):
            events.append(("cancel",))

    class Response:
        status = 200

        def read(self):
            timers[0].callback()
            raise OSError("socket was shut down")

        def close(self):
            events.append(("response closed",))

    class Connection:
        def __init__(self, host, port, timeout):
            assert host == "127.0.0.1" and port == 8101
            self.sock = Peer()

        def connect(self):
            pass

        def request(self, method, path, body, headers):
            assert method == "POST" and path == "/ontop/reformulate"
            assert urllib.parse.parse_qs(body.decode()) == {"query": ["same query"]}

        def getresponse(self):
            return Response()

        def close(self):
            events.append(("connection closed",))

    monkeypatch.setattr(router, "HTTPConnection", Connection)
    monkeypatch.setattr(router.threading, "Timer", Timer)
    target = SimpleNamespace(port=8101)
    with pytest.raises(TimeoutError, match="budget"):
        router.forward(target, "same query", router.Deadline.after(3))
    assert sum(event[0] == "shutdown" for event in events) == 1
    assert events[-3:] == [("cancel",), ("response closed",), ("connection closed",)]


def test_deadline_shutdown_interrupts_a_real_response_after_its_headers_arrived(
    router, monkeypatch
):
    """A buffered HTTP body read must wake up even if it keeps no connection.sock."""
    body_started, release_body, expire = threading.Event(), threading.Event(), threading.Event()
    timers = []

    class Backend(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.end_headers()
            self.wfile.write(b"x")
            self.wfile.flush()
            body_started.set()
            assert release_body.wait(3)

        def log_message(self, *_):
            pass

    class ControlledTimer:
        def __init__(self, timeout, callback):
            self.callback = callback
            self.cancelled = False
            timers.append(self)

        def start(self):
            def fire():
                assert expire.wait(3)
                if not self.cancelled:
                    self.callback()

            self.thread = threading.Thread(target=fire, daemon=True)
            self.thread.start()

        def cancel(self):
            self.cancelled = True

    monkeypatch.setattr(router.threading, "Timer", ControlledTimer)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Backend)
    serving = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
    serving.start()
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                router.forward,
                SimpleNamespace(port=server.server_port),
                "a query",
                router.Deadline.after(5),
            )
            try:
                assert body_started.wait(2)
                assert not pending.done()
                expire.set()
                # A Future wait timeout has no "budget" text; it cannot count as
                # proof that forward itself interrupted the body read.
                with pytest.raises(TimeoutError, match="budget"):
                    pending.result(timeout=2)
            finally:
                release_body.set()
                expire.set()
    finally:
        release_body.set()
        expire.set()
        server.shutdown()
        server.server_close()
        serving.join(timeout=2)
        for timer in timers:
            timer.thread.join(timeout=2)


@pytest.mark.parametrize("status", [200, 400])
def test_forward_preserves_unicode_sparql_and_a_large_native_head_body(router, status):
    query = 'SELECT ?s WHERE { ?s ?p "따옴표" }'
    # Well below Lambda's existing response limit; no new transport truncation.
    payload = (
        "ans1(t)\nCONSTRUCT [t] [t/RDF(t1,xsd:string)]\nNATIVE [t1]\nSELECT '"
        + "가나다" * 100_000
        + '\' AS "t1"\n'
    ).encode()
    observed = []

    class Backend(BaseHTTPRequestHandler):
        def do_POST(self):
            observed.append(
                (
                    self.path,
                    urllib.parse.parse_qs(
                        self.rfile.read(int(self.headers["Content-Length"])).decode()
                    ),
                )
            )
            self.send_response(status)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Backend)
    serving = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
    serving.start()
    try:
        assert router.forward(
            SimpleNamespace(port=server.server_port), query, router.Deadline.after(5)
        ) == (status, payload)
    finally:
        server.shutdown()
        server.server_close()
        serving.join(timeout=2)
    assert observed == [("/ontop/reformulate", {"query": [query]})]


def left_computing(router, monkeypatch, cpu, *, leased=()):
    """A request whose caller's time ran out, of an engine whose CPU time reads `cpu`, one
    reading after another; the k-th wait of the watcher finds another request being served
    where k is in `leased`. The engine, and the waits."""
    readings, waits = iter(cpu), []
    monkeypatch.setattr(router, "computed_seconds", lambda process: next(readings))
    target = router.served["p", 1]

    def sleep(seconds):
        waits.append(seconds)
        with router.guard:
            target.leases = int(len(waits) in leased)

    monkeypatch.setattr(router.time, "sleep", sleep)
    with pytest.raises(TimeoutError, match="budget"), router.endpoint("p", 1):
        raise TimeoutError("Ontop request budget expired reading its response")
    return target, waits


@pytest.fixture
def engine(router, monkeypatch, tmp_path):
    """An engine that has served, and the threads that watch and stop one."""
    records(router, monkeypatch, {1: "published"}, active=1)
    started = starts(router, monkeypatch, tmp_path)
    with router.endpoint("p", 1):
        pass
    threads = []
    original = threading.Thread

    def thread(*args, **kwargs):
        threads.append(original(*args, **kwargs))
        return threads[-1]

    monkeypatch.setattr(router.threading, "Thread", thread)
    return SimpleNamespace(started=started, threads=threads)


def test_an_engine_that_computes_on_for_a_caller_gone_is_stopped_and_the_next_starts_another(
    router, monkeypatch, engine
):
    logs = []

    def log(line):
        logs.append(line)
        if "ontop.abandoned" in line:  # before it is stopped no other request is given it
            assert router.served["p", 1].retired

    monkeypatch.setattr(router, "log", log)
    target, waits = left_computing(router, monkeypatch, [100.0, 129.5])
    finished(engine.threads)
    assert waits == [router.ABANDONED_SECONDS]
    assert target.stopped and target.process.stopped and not router.served
    assert router.ports.used == {}
    events = [json.loads(line) for line in logs if line.startswith("{")]
    assert {"event": "ontop.abandoned", "project": "p", "version": 1} in events
    with router.endpoint("p", 1) as another:
        assert another is not target
    assert engine.started == [("p", 1), ("p", 1)]


@pytest.mark.parametrize("cpu", [[100.0, 100.2], [None, None], [100.0, None]])
def test_an_engine_whose_reformulation_ended_is_kept(router, monkeypatch, engine, cpu):
    target, _ = left_computing(router, monkeypatch, cpu)
    finished(engine.threads)
    assert not target.retired and router.served["p", 1] is target
    assert not target.watched  # the next one given up is watched again


def test_what_an_engine_computes_for_another_request_is_not_left_over(router, monkeypatch, engine):
    # Busy for someone over the first wait and into the second, idle over the third.
    cpu = [0.0, 30.0, 30.0, 60.0, 60.0, 60.1]
    target, waits = left_computing(router, monkeypatch, cpu, leased={1})
    finished(engine.threads)
    assert len(waits) == 3
    assert not target.retired and not target.process.stopped


def test_a_request_answered_meanwhile_is_not_taken_for_one_left_over(router, monkeypatch, engine):
    target = router.served["p", 1]
    readings = iter([0.0, 30.0, 30.0, 30.0])

    def computed(process):
        if (read := next(readings)) == 30.0 and target.requests == 2:
            target.requests += 1  # asked and answered while the watcher waited
        return read

    monkeypatch.setattr(router, "computed_seconds", computed)
    monkeypatch.setattr(router.time, "sleep", lambda seconds: None)
    with pytest.raises(TimeoutError), router.endpoint("p", 1):
        raise TimeoutError
    finished(engine.threads)
    assert next(readings, "all read") == "all read"
    assert not target.retired


def test_only_a_request_given_up_has_its_engine_watched(router, monkeypatch, engine):
    monkeypatch.setattr(router, "computed_seconds", lambda process: pytest.fail("watched"))
    with router.endpoint("p", 1):
        pass
    with pytest.raises(ValueError, match="no answer"), router.endpoint("p", 1):
        raise ValueError("no answer")
    assert engine.threads == []


def test_an_engine_is_watched_by_one_thread_however_many_give_up(router, monkeypatch, engine):
    target = router.served["p", 1]
    waiting, end = threading.Event(), threading.Event()

    def sleep(seconds):
        waiting.set()
        assert end.wait(3)

    monkeypatch.setattr(router, "computed_seconds", lambda process: 0.0)
    monkeypatch.setattr(router.time, "sleep", sleep)
    router.watch(target)
    assert waiting.wait(3)
    router.watch(target)
    assert len(engine.threads) == 1
    end.set()
    finished(engine.threads)


def test_the_cpu_time_of_a_process_is_read_past_its_name(router, monkeypatch):
    fields = ["S", *map(str, range(4, 14)), "250", "50", *map(str, range(16, 53))]
    held = {"/proc/7/stat": f"7 (java (x) y) {' '.join(fields)}\n", "/proc/8/stat": "8 (java) S"}

    class Opened:
        def __init__(self, path, **_):
            if path not in held:
                raise FileNotFoundError(path)
            self.text = held[path]

        def __enter__(self):
            return SimpleNamespace(read=lambda: self.text)

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(router, "open", Opened, raising=False)
    monkeypatch.setattr(router.os, "sysconf", lambda name: {"SC_CLK_TCK": 100}[name])
    assert router.computed_seconds(SimpleNamespace(pid=7)) == 3.0
    assert router.computed_seconds(SimpleNamespace(pid=8)) is None  # cut short
    assert router.computed_seconds(SimpleNamespace(pid=9)) is None  # gone
    assert router.computed_seconds(SimpleNamespace()) is None


def test_router_remains_parseable_by_the_containers_python_310():
    import ast

    ast.parse(ROUTER.read_text(), feature_version=(3, 10))
