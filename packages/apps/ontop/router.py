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
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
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
    def __init__(self, project: str, version: int, port: int, process: subprocess.Popen):
        self.project = project
        self.version = version
        self.port = port
        self.process = process
        self.used = time.monotonic()


served: dict[tuple[str, int], Served] = {}
guard = threading.Lock()
starting: dict[tuple[str, int], threading.Lock] = {}
# A project's active version as last read, and when (monotonic).
active: dict[str, tuple[int, float]] = {}


class PortPool:
    """Reservations cover startup, serving and shutdown; return only after process exit."""

    def __init__(self):
        self.free = list(range(8101, 9000))
        self.used = set()
        self.lock = threading.Lock()

    def __next__(self):
        with self.lock:
            if not self.free:
                raise RuntimeError("No Ontop port is available")
            port = heapq.heappop(self.free)
            self.used.add(port)
            return port

    def release(self, port):
        with self.lock:
            if port in self.used:
                self.used.remove(port)
                heapq.heappush(self.free, port)


ports = PortPool()
# A project id as the API makes them: it names a record, an S3 folder and a local one.
PROJECT = re.compile(r"[A-Za-z0-9_-]{1,64}")
# The versions a caller may name: never a discarded one.
SERVED_STATUSES = ("published", "candidate")


def log(message: str) -> None:
    print(message, flush=True)


def _item(project: str, sk: str, query: str) -> str:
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
    ).stdout.strip()
    return "" if found == "None" else found


def active_version(project: str) -> int:
    found = _item(project, "KNOWLEDGE#active", "Item.version.N")
    if not found:
        raise LookupError(f"{project} has no active knowledge")
    return int(found)


def check_version(project: str, version: int) -> None:
    """LookupError unless `version` is one of the project's own, published or candidate."""
    found = _item(project, f"KNOWLEDGE#v{version:06d}", "Item.knowledge.S")
    status = json.loads(found).get("status") if found else None
    if status not in SERVED_STATUSES:
        raise LookupError(f"{project} has no version {version} to serve ({status or 'none'})")


def wanted_version(project: str) -> int:
    """The project's active version, read again past FRESH_SECONDS."""
    now = time.monotonic()
    with guard:
        known = active.get(project)
    if known and now - known[1] < FRESH_SECONDS:
        return known[0]
    version = active_version(project)
    with guard:
        active[project] = (version, now)
    return version


def wait_until_listening(port: int, process: subprocess.Popen) -> None:
    deadline = time.monotonic() + START_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Ontop exited with {process.returncode}")
        with socket.socket() as probe:
            probe.settimeout(1)
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.5)
    raise TimeoutError("Ontop did not start in time")


def start(project: str, version: int) -> Served:
    port = next(ports)
    # A folder of its own: a process stopped later removes its own files, never those
    # of another serving the same version.
    folder = f"{KNOWLEDGE}/{project}/v{version:04d}-{port}"
    process = None
    try:
        os.makedirs(folder, exist_ok=True)
        prefix = f"s3://{BUCKET}/projects/{project}/knowledge/v{version:04d}"
        for name in FILES:
            subprocess.run(
                ["aws", "s3", "cp", "--only-show-errors", f"{prefix}/{name}", f"{folder}/{name}"],
                check=True,
            )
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
        wait_until_listening(port, process)
        log(f"serving {project} v{version} on {port}")
        return Served(project, version, port, process)

    except BaseException:
        if process is not None:
            _terminate(process)
        shutil.rmtree(folder, ignore_errors=True)
        ports.release(port)
        raise


def _terminate(process):
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=20)


def stop(old: Served) -> None:
    _terminate(old.process)
    shutil.rmtree(f"{KNOWLEDGE}/{old.project}/v{old.version:04d}-{old.port}", ignore_errors=True)
    ports.release(old.port)
    log(f"stopped {old.project} v{old.version}")


def endpoint(project: str, version: int | None = None) -> Served:
    """The live process for the project's `version` (None: its active one), started when
    there is none."""
    if version is None:
        version = wanted_version(project)
    else:
        check_version(project, version)
    key = (project, version)
    with guard:
        lock = starting.setdefault(key, threading.Lock())
    with lock:
        current = served.get(key)
        if current and current.process.poll() is None:
            current.used = time.monotonic()
            return current
        fresh = start(project, version)
        with guard:
            served[key] = fresh
            idle = sorted(served.items(), key=lambda s: s[1].used)
            evicted = [s for k, s in idle[: max(0, len(served) - MOST)] if k != key]
            for old in evicted:
                served.pop((old.project, old.version), None)
        if evicted:
            log(f"evicted {', '.join(f'{o.project} v{o.version}' for o in evicted)}")
        for old in [*evicted, *([current] if current else [])]:
            if old is not fresh:
                stop(old)
        return fresh


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.path != "/ontop/reformulate":
            self.send_error(404)
            return
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        form = urllib.parse.parse_qs(body)
        project = (form.get("project") or [""])[0]
        query = (form.get("query") or [""])[0]
        asked = (form.get("version") or [""])[0]
        if not project or not query:
            self.send_error(400, "project and query are required")
            return
        if not PROJECT.fullmatch(project):
            self.send_error(400, "not a project id")
            return
        # A version is a number, nothing else: it names a record and an S3 folder.
        if asked and not (asked.isascii() and asked.isdigit() and 0 < int(asked) < 10**6):
            self.send_error(400, "version must be a positive integer")
            return
        try:
            target = endpoint(project, int(asked) if asked else None)
            request = urllib.request.Request(
                f"http://127.0.0.1:{target.port}/ontop/reformulate",
                data=urllib.parse.urlencode({"query": query}).encode(),
                headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
            )
            with urllib.request.urlopen(request, timeout=55) as response:
                status, payload = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, payload = error.code, error.read()
        except Exception as error:  # reported to the caller, who says it did not answer
            status, payload = 502, f"{type(error).__name__}: {error}".encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        log(format % args)


if __name__ == "__main__":
    log(f"routing on {PORT}, {MOST} processes of {HEAP} at most")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
