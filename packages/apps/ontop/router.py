#!/usr/bin/env python3
"""Routes SPARQL to the Ontop process of a project's knowledge version.

Ontop holds one mapping per process. This router starts one for a version the first
time it is asked about it (the version's mapping, ontology and metadata, copied from
S3), keeps a few, and lets the longest unused go. The version is the one the caller
reads the question with (a candidate's too, for its evaluation), a published or
candidate version of the project's own records; a caller naming none gets the active
one, read again every little while, so a published version needs no restart. Standard
library only, and the AWS CLI.
"""

import heapq
import json
import math
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TABLE = os.environ["KNORIA_TABLE_NAME"]
BUCKET = os.environ["KNORIA_ARTIFACT_BUCKET"]
# Processes kept at once, and each one's heap: they share the task's memory.
MOST = int(os.environ.get("KNORIA_ONTOP_PROCESSES", "4"))
HEAP = os.environ.get("KNORIA_ONTOP_HEAP", "640m")
# How long a project's active version is trusted before it is read again.
FRESH_SECONDS = int(os.environ.get("KNORIA_ONTOP_FRESH_SECONDS", "30"))
# How long a new process may take before it takes requests.
START_SECONDS = 90
PREPARE_SECONDS = 85
TRANSLATE_SECONDS = 55
# How long a process's first repository initialization may take. Like a start, it is
# the engine's own work, timed by the engine and not by the request that set it off.
INITIALIZE_SECONDS = PREPARE_SECONDS
# A reformulation cannot be told to stop, and one whose terms multiply as they are simplified
# never ends: seven were found computing hours after their callers had gone, each a CPU of its
# own (2026-12-26). An engine still computing over this long with no one asking is stopped.
ABANDONED_SECONDS = 30
# ReformulateController gets the repository connection (and initializes it) before
# reformulating this query. It never executes the resulting SQL.
READY_QUERY = "SELECT (1 AS ?ready) WHERE {}"
FILES = ("mapping.ttl", "ontology.ttl", "ontop-metadata.json")
# Where Ontop is installed, where versions are copied to, and where the router listens.
ONTOP = os.environ.get("KNORIA_ONTOP_BIN", "/opt/ontop/ontop")
KNOWLEDGE = os.environ.get("KNORIA_KNOWLEDGE_DIR", "/knowledge")
PORT = int(os.environ.get("KNORIA_ROUTER_PORT", "8080"))
# Athena engine 3 is Trino: the driver never connects; the factories make the SQL Athena's.
_FACTORIES = "it.unibz.inf.ontop"
PROPERTIES = "\n".join(
    [
        "jdbc.url = jdbc:trino://translate-only:1/awsdatacatalog",
        "jdbc.driver = io.trino.jdbc.TrinoDriver",
        "jdbc.user = translate-only",
        "jdbc.pool.keepAlive = false",
        "io.trino.jdbc.TrinoDriver-symbolFactory = "
        f"{_FACTORIES}.model.term.functionsymbol.db.impl.AthenaDBFunctionSymbolFactory",
        f"io.trino.jdbc.TrinoDriver-typeFactory = {_FACTORIES}.model.type.impl.AthenaDBTypeFactory",
        "io.trino.jdbc.TrinoDriver-serializer = "
        f"{_FACTORIES}.generation.serializer.impl.TrinoSelectFromWhereSerializer",
        "io.trino.jdbc.TrinoDriver-normalizer = "
        f"{_FACTORIES}.generation.normalization.impl."
        "OnlyInPresenceOfDistinctProjectOrderByTermsNormalizer",
        "",
    ]
)


class Served:
    def __init__(
        self, project: str, version: int, reservation, process: subprocess.Popen, folder: str
    ):
        self.project = project
        self.version = version
        self.reservation = reservation
        self.port = reservation.port
        self.folder = folder
        self.process = process
        self.used = time.monotonic()
        self.leases = 0
        self.requests = 0
        self.retired = False
        self.stopped = False
        self.stop_lock = threading.Lock()
        self.ready = False
        self.ready_lock = threading.Lock()
        self.reaping = False
        self.watched = False


served: dict[tuple[str, int], Served] = {}
guard = threading.Lock()
# Serializes starts/evictions, while request completion only needs guard.
starting = threading.Lock()
# A project's active version as last read, and when (monotonic).
active: dict[str, tuple[int, float]] = {}


@dataclass(frozen=True)
class Reservation:
    port: int
    generation: int


class EngineBusy(RuntimeError):
    pass


@dataclass(frozen=True)
class Deadline:
    until: float

    @classmethod
    def after(cls, seconds: float):
        return cls(time.monotonic() + seconds)

    def left(self, cap: float | None = None) -> float:
        remaining = self.until - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Ontop request budget expired")
        return remaining if cap is None else min(cap, remaining)


@contextmanager
def held(lock, deadline: Deadline | None = None):
    if deadline is None:
        lock.acquire()
    elif not lock.acquire(timeout=deadline.left()):
        raise TimeoutError("Ontop request budget expired waiting for an engine")
    try:
        if deadline is not None:
            deadline.left()
        yield
    finally:
        lock.release()


class PortPool:
    """Reservations cover startup, serving and shutdown; return only after process exit."""

    def __init__(self):
        self.free = list(range(8101, 9000))
        self.used = {}
        self.generation = 0
        self.lock = threading.Lock()

    def acquire(self):
        with self.lock:
            # Failed starts and asynchronous shutdowns still occupy memory. Their
            # reservations count until exit, even before/after a cache entry exists.
            if len(self.used) >= MOST:
                raise EngineBusy("Ontop process capacity is still occupied")
            if not self.free:
                raise RuntimeError("No Ontop port is available")
            port = heapq.heappop(self.free)
            self.generation += 1
            reservation = Reservation(port, self.generation)
            self.used[port] = reservation
            return reservation

    def release(self, reservation):
        with self.lock:
            if self.used.get(reservation.port) == reservation:
                del self.used[reservation.port]
                heapq.heappush(self.free, reservation.port)


ports = PortPool()
# A project id as the API makes them: it names a record and an S3 folder.
PROJECT = re.compile(r"[A-Za-z0-9_-]{1,64}")
# The versions a caller may name: never a discarded one.
SERVED_STATUSES = ("published", "candidate")


def log(message: str) -> None:
    print(message, flush=True)


def _item(project: str, sk: str, query: str, deadline: Deadline | None = None) -> str:
    deadline = deadline or Deadline.after(START_SECONDS)
    key = json.dumps({"PK": {"S": f"PROJECT#{project}"}, "SK": {"S": sk}})
    found = subprocess.run(
        [
            "aws",
            "dynamodb",
            "get-item",
            "--table-name",
            TABLE,
            "--key",
            key,
            "--query",
            query,
            "--output",
            "text",
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=deadline.left(),
    ).stdout.strip()
    deadline.left()
    return "" if found == "None" else found


def active_version(project: str, deadline: Deadline | None = None) -> int:
    found = _item(project, "KNOWLEDGE#active", "Item.version.N", deadline)
    if not found:
        raise LookupError(f"{project} has no active knowledge")
    return int(found)


def check_version(project: str, version: int, deadline: Deadline | None = None) -> None:
    """LookupError unless `version` is one of the project's own, published or candidate."""
    found = _item(project, f"KNOWLEDGE#v{version:06d}", "Item.knowledge.S", deadline)
    status = json.loads(found).get("status") if found else None
    if status not in SERVED_STATUSES:
        raise LookupError(f"{project} has no version {version} to serve ({status or 'none'})")


def wanted_version(project: str, deadline: Deadline | None = None) -> int:
    """The project's active version, read again past FRESH_SECONDS."""
    now = time.monotonic()
    with guard:
        known = active.get(project)
    if known and now - known[1] < FRESH_SECONDS:
        return known[0]
    version = active_version(project, deadline)
    with guard:
        active[project] = (version, now)
    return version


def wait_until_listening(
    port: int, process: subprocess.Popen, deadline: Deadline | None = None
) -> None:
    deadline = deadline or Deadline.after(START_SECONDS)
    while True:
        deadline.left()
        if process.poll() is not None:
            raise RuntimeError(f"Ontop exited with {process.returncode}")
        with socket.socket() as probe:
            probe.settimeout(deadline.left(1))
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                deadline.left()
                return
        time.sleep(deadline.left(0.5))


def start(project: str, version: int, deadline: Deadline | None = None) -> Served:
    deadline = deadline or Deadline.after(START_SECONDS)
    deadline.left()
    started_at = time.monotonic()
    os.makedirs(KNOWLEDGE, exist_ok=True)
    reservation = ports.acquire()
    port = reservation.port
    # Local files belong to this process, even across restarts of the same version.
    try:
        folder = tempfile.mkdtemp(prefix="ontop-", dir=KNOWLEDGE)
    except BaseException:
        ports.release(reservation)
        raise
    process = None
    try:
        prefix = f"s3://{BUCKET}/projects/{project}/knowledge/v{version:04d}"
        for name in FILES:
            subprocess.run(
                ["aws", "s3", "cp", "--only-show-errors", f"{prefix}/{name}", f"{folder}/{name}"],
                check=True,
                timeout=deadline.left(),
            )
            deadline.left()
        with open(f"{folder}/ontop.properties", "w", encoding="utf-8") as properties:
            properties.write(PROPERTIES)
        env = {**os.environ, "JAVA_TOOL_OPTIONS": f"-Xmx{HEAP}"}
        process = subprocess.Popen(
            [
                ONTOP,
                "endpoint",
                "--mapping",
                f"{folder}/mapping.ttl",
                "--ontology",
                f"{folder}/ontology.ttl",
                "--db-metadata",
                f"{folder}/ontop-metadata.json",
                "--properties",
                f"{folder}/ontop.properties",
                "--lazy",
                "--port",
                str(port),
            ],
            env=env,
        )
        wait_until_listening(port, process, deadline)
        log(f"serving {project} v{version} on {port}")
        log(
            json.dumps(
                {
                    "event": "ontop.start",
                    "project": project,
                    "version": version,
                    "seconds": time.monotonic() - started_at,
                    "rss_bytes": resident_bytes(process),
                }
            )
        )
        return Served(project, version, reservation, process, folder)

    except BaseException:
        if process is not None:
            # Reap outside the exhausted request budget. The reservation keeps this
            # process inside MOST until it has actually exited.
            failed = Served(project, version, reservation, process, folder)
            failed.retired = True
            reap(failed)
        else:
            shutil.rmtree(folder, ignore_errors=True)
            ports.release(reservation)
        raise


def _terminate(process, deadline: Deadline | None = None):
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=20 if deadline is None else deadline.left(20))
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=20 if deadline is None else deadline.left(20))


def resident_bytes(process) -> int | None:
    pid = getattr(process, "pid", None)
    if not isinstance(pid, int):
        return None
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8") as stream:
            for line in stream:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError):
        pass
    return None


def computed_seconds(process) -> float | None:
    """The CPU time a process has used, or None where it is not to be read."""
    pid = getattr(process, "pid", None)
    if not isinstance(pid, int):
        return None
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as stream:
            # The command's name, in parentheses, may hold spaces: the fields after it.
            fields = stream.read().rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return None


def watch(target: Served) -> None:
    """After a request that outlived its caller's time: the engine is stopped if it goes on
    computing while no one asks it anything, and kept if the reformulation came to its end.
    The next request starts another."""
    with guard:
        if target.watched or target.retired:
            return
        target.watched = True

    def abandoned() -> bool:
        while True:
            with guard:
                if target.retired or target.stopped:
                    return False
                asked, free = target.requests, not target.leases
            before = computed_seconds(target.process)
            time.sleep(ABANDONED_SECONDS)
            after = computed_seconds(target.process)
            with guard:
                if not free or target.leases or target.requests != asked:
                    continue  # it computes for another request
                if before is None or after is None or after - before < ABANDONED_SECONDS / 2:
                    return False
                target.retired = True
                return True

    def run():
        stopping = abandoned()
        with guard:
            target.watched = False
        if stopping:
            log(
                json.dumps(
                    {
                        "event": "ontop.abandoned",
                        "project": target.project,
                        "version": target.version,
                    }
                )
            )
            reap(target)

    threading.Thread(target=run, daemon=True, name="ontop-watcher").start()


def reap(old: Served) -> None:
    """At most MOST reapers: reservations are held until the process is reaped."""
    with guard:
        if old.reaping or old.stopped or old.leases:
            return
        old.reaping = True

    def run():
        while True:
            try:
                stop(old)
                return
            except subprocess.TimeoutExpired:
                # Even after SIGKILL a process can take time to exit. Keep its port,
                # folder and capacity reservation; never reuse them prematurely.
                continue
            except Exception as error:
                log(json.dumps({"event": "ontop.cleanup_failed", "kind": type(error).__name__}))
                return

    threading.Thread(target=run, daemon=True, name="ontop-reaper").start()


def stop(old: Served, deadline: Deadline | None = None) -> None:
    # One shutdown per generation. A late duplicate cannot remove a newer folder or
    # return the port that a newer process now owns.
    with held(old.stop_lock, deadline):
        with guard:
            if old.stopped:
                return
            if old.leases:
                raise EngineBusy("Ontop engine is serving a request")
            old.retired = True
        try:
            _terminate(old.process, deadline)
        except (TimeoutError, subprocess.TimeoutExpired):
            reap(old)
            raise
        shutil.rmtree(old.folder, ignore_errors=True)
        ports.release(old.reservation)
        with guard:
            old.stopped = True
            key = (old.project, old.version)
            if served.get(key) is old:
                served.pop(key)
        log(f"stopped {old.project} v{old.version}")


def _acquire(project: str, version: int, deadline: Deadline | None = None) -> Served:
    deadline = deadline or Deadline.after(START_SECONDS)
    deadline.left()
    key = (project, version)
    with guard:
        current = served.get(key)
        if current and not current.retired and current.process.poll() is None:
            current.leases += 1
            current.used = time.monotonic()
            return current
    with held(starting, deadline):
        with guard:
            current = served.get(key)
            if current and not current.retired and current.process.poll() is None:
                current.leases += 1
                current.used = time.monotonic()
                return current
            if current and current.leases:
                raise EngineBusy("Previous Ontop request has not finished")
            old = current
            if old is None and len(served) >= MOST:
                idle = [s for s in served.values() if not s.leases]
                if not idle:
                    raise EngineBusy("All Ontop engines are serving requests")
                old = min(idle, key=lambda s: s.used)
            if old:
                old.retired = True
        if old:
            if (old.project, old.version) != key:
                log(
                    json.dumps(
                        {
                            "event": "ontop.eviction",
                            "project": old.project,
                            "version": old.version,
                        }
                    )
                )
            stop(old, deadline)
        # The start has its own time (START_SECONDS), not the caller's: a caller that
        # gives up mid-boot must not take the booted process down with it. On one task
        # with more projects asked than engines, boots killed at their callers' deadlines
        # (2026-12-03: 175 stops for 97 starts) took the CPU every other start needed.
        # Callers queued behind it still wait within their own deadlines (`starting`).
        fresh = start(project, version)
        with guard:
            fresh.leases = 1
            served[key] = fresh
        return fresh


@contextmanager
def endpoint(
    project: str,
    version: int | None = None,
    deadline: Deadline | None = None,
    phase: str = "translate",
):
    """Lease the exact engine through forwarding AND reading the response body."""
    began = time.monotonic()
    deadline = deadline or Deadline.after(TRANSLATE_SECONDS)
    if version is None:
        version = wanted_version(project, deadline)
    else:
        check_version(project, version, deadline)
    target = _acquire(project, version, deadline)
    acquired = time.monotonic()
    with guard:
        cold = not target.ready
        if phase == "translate":
            target.requests += 1
    given_up = False
    try:
        yield target
    except TimeoutError:
        given_up = True
        raise
    finally:
        rss = resident_bytes(target.process)
        with guard:
            target.leases -= 1
            target.used = time.monotonic()
            retired = target.retired and target.leases == 0
        if retired:
            reap(target)
        elif given_up:
            watch(target)
        log(
            json.dumps(
                {
                    "event": "ontop.request",
                    "phase": phase,
                    "project": project,
                    "version": version,
                    "cold": cold,
                    "wait_seconds": acquired - began,
                    "seconds": time.monotonic() - acquired,
                    "rss_bytes": rss,
                }
            )
        )


def forward(target: Served, query: str, deadline: Deadline) -> tuple[int, bytes]:
    """Read the complete reformulation within the remaining wall-clock budget.

    A socket inactivity timeout alone permits a slowly streamed body to outlive its
    request. The deadline shuts down this request's socket even during a body read.
    It never closes another lease's connection to the same JVM.
    """
    connection = HTTPConnection("127.0.0.1", target.port, timeout=deadline.left())
    expired = threading.Event()
    timer = None
    response = None
    try:
        connection.connect()
        deadline.left()
        peer = connection.sock
        assert peer is not None
        peer.settimeout(deadline.left())

        def expire():
            expired.set()
            with suppress(OSError):
                peer.shutdown(socket.SHUT_RDWR)

        timer = threading.Timer(deadline.left(), expire)
        timer.daemon = True
        timer.start()
        connection.request(
            "POST",
            "/ontop/reformulate",
            urllib.parse.urlencode({"query": query}).encode(),
            {"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
        )
        response = connection.getresponse()
        payload = response.read()
        if expired.is_set():
            raise TimeoutError("Ontop request budget expired reading its response")
        deadline.left()
        return response.status, payload
    except Exception as error:
        if expired.is_set():
            raise TimeoutError("Ontop request budget expired reading its response") from error
        raise
    finally:
        if timer is not None:
            timer.cancel()
        if response is not None:
            response.close()
        connection.close()


def ensure_ready(target: Served, deadline: Deadline) -> bool:
    """One repository initialization shared by prepare and ordinary translations.

    The caller's deadline bounds its wait for the initialization lock and, after it,
    its answer. The initialization itself runs on INITIALIZE_SECONDS: one that fails
    or overruns that is the engine's failure and retires it; a caller whose own budget
    ran out meanwhile gets a timeout, and the next caller the initialized engine.
    """
    with held(target.ready_lock, deadline):
        with guard:
            if target.retired or target.stopped or target.process.poll() is not None:
                raise EngineBusy("Ontop engine is no longer available")
            if target.ready:
                return True
        try:
            initializing = Deadline.after(INITIALIZE_SECONDS)
            status, _ = forward(target, READY_QUERY, initializing)
            if status != 200:
                raise RuntimeError(f"Ontop initialization returned HTTP {status}")
            initializing.left()
        except BaseException:
            with guard:
                target.retired = True
            raise
        with guard:
            target.ready = True
    deadline.left()
    return False


def request_budget(form, prepare: bool) -> Deadline:
    default = PREPARE_SECONDS if prepare else TRANSLATE_SECONDS
    cap = START_SECONDS if prepare else TRANSLATE_SECONDS
    raw = (form.get("timeout_s") or [str(default)])[0]
    try:
        seconds = float(raw)
    except (ValueError, TypeError):
        raise ValueError("timeout_s must be a positive finite number") from None
    if not math.isfinite(seconds) or not 0 < seconds <= cap:
        raise ValueError(f"timeout_s must be greater than zero and at most {cap}")
    return Deadline.after(seconds)


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.path not in {"/ontop/reformulate", "/ontop/prepare"}:
            self.send_error(404)
            return
        prepare = self.path == "/ontop/prepare"
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        form = urllib.parse.parse_qs(body, keep_blank_values=True)
        project = (form.get("project") or [""])[0]
        query = (form.get("query") or [""])[0]
        asked = (form.get("version") or [""])[0]
        if not project or (not prepare and not query) or (prepare and not asked):
            self.send_error(
                400,
                "project and version are required" if prepare else "project and query are required",
            )
            return
        if not PROJECT.fullmatch(project):
            self.send_error(400, "not a project id")
            return
        # A version is a number, nothing else: it names a record and an S3 folder.
        if asked and not (asked.isascii() and asked.isdigit() and 0 < int(asked) < 10**6):
            self.send_error(400, "version must be a positive integer")
            return
        try:
            deadline = request_budget(form, prepare)
        except ValueError as error:
            self.send_error(400, str(error))
            return
        content_type = "text/plain; charset=utf-8"
        try:
            with endpoint(
                project,
                int(asked) if asked else None,
                deadline,
                "prepare" if prepare else "translate",
            ) as target:
                reused = ensure_ready(target, deadline)
                if prepare:
                    status, payload = (
                        200,
                        json.dumps(
                            {
                                "ready": True,
                                "project_id": project,
                                "version": target.version,
                                "reused": reused,
                            }
                        ).encode(),
                    )
                    content_type = "application/json"
                else:
                    status, payload = forward(target, query, deadline)
        except EngineBusy as error:
            log(json.dumps({"event": "ontop.busy", "project": project}))
            status, payload = 503, str(error).encode()
        except (TimeoutError, subprocess.TimeoutExpired):
            status, payload = 504, b"Ontop request budget expired"
        except Exception as error:  # reported to the caller, who says it did not answer
            status, payload = 502, f"{type(error).__name__}: {error}".encode()
        with suppress(BrokenPipeError, ConnectionResetError):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        log(format % args)


if __name__ == "__main__":
    log(f"routing on {PORT}, {MOST} processes of {HEAP} at most")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
