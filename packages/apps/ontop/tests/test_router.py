"""The router serves the knowledge version a caller names, one of the project's own and
not discarded, each in a process and a folder of its own."""

import importlib.util
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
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
        port = next(router.ports)
        (tmp_path / project / f"v{version:04d}-{port}").mkdir(parents=True)
        started.append((project, version))
        return router.Served(project, version, port, Process())

    monkeypatch.setattr(router, "start", start)
    return started


def test_the_version_asked_is_served_a_candidate_too(router, monkeypatch, tmp_path):
    records(router, monkeypatch, {3: "published", 4: "candidate"}, active=3)
    started = starts(router, monkeypatch, tmp_path)
    assert router.endpoint("p", 4).version == 4
    assert router.endpoint("p").version == 3
    assert router.endpoint("p", 4).version == 4  # the running one
    assert started == [("p", 4), ("p", 3)]


def test_a_discarded_or_unknown_version_is_not_served(router, monkeypatch, tmp_path):
    records(router, monkeypatch, {3: "published", 5: "discarded"}, active=3)
    started = starts(router, monkeypatch, tmp_path)
    for version in (5, 9):
        with pytest.raises(LookupError):
            router.endpoint("p", version)
    assert started == []


def test_the_longest_unused_goes_with_its_own_folder_alone(router, monkeypatch, tmp_path):
    records(router, monkeypatch, {1: "published", 2: "published", 3: "candidate"}, active=1)
    starts(router, monkeypatch, tmp_path)
    first = router.endpoint("p", 1)
    router.endpoint("p", 2)
    router.endpoint("p", 3)  # a third, past two at most: the first goes
    assert first.process.stopped
    assert sorted(v for _, v in router.served) == [2, 3]
    folders = sorted(p.name for p in (tmp_path / "p").iterdir())
    assert len(folders) == 2 and not any(f.startswith("v0001-") for f in folders)


def test_ports_are_reused_across_more_starts_than_the_port_range(router, monkeypatch, tmp_path):
    monkeypatch.setattr(router, "check_version", lambda *_: None)
    starts(router, monkeypatch, tmp_path)
    for version in range(1, 1100):
        router.endpoint("p", version)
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
    assert router.ports.used == set()
    assert next(router.ports) == 8101
    assert not list((tmp_path / "p").iterdir())
    if stage == "listen":
        assert process.stopped


def test_killed_process_is_reaped_before_its_port_can_be_reused(router, monkeypatch):
    port = next(router.ports)
    process = Process()
    calls = []

    def wait(timeout):
        calls.append("wait")
        assert port in router.ports.used
        if len(calls) == 1:
            raise router.subprocess.TimeoutExpired("ontop", timeout)

    monkeypatch.setattr(process, "wait", wait)
    monkeypatch.setattr(process, "kill", lambda: calls.append("kill"), raising=False)
    router.stop(router.Served("p", 1, port, process))
    assert calls == ["wait", "kill", "wait"]
    assert next(router.ports) == port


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
