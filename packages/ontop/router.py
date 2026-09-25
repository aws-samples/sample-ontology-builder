#!/usr/bin/env python3
"""Routes SPARQL to the Ontop process of its project's active knowledge version.

Ontop holds one mapping per process. This router starts one for a project the first
time it is asked about it (its active version's mapping, ontology and metadata, copied
from S3), keeps a few, and lets the longest unused go. A project's active version is
read again every little while: a newer version is served by a new process, so a
published version needs no restart. Standard library only, and the AWS CLI.
"""

import json
import os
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
        self.checked = time.monotonic()


served: dict[str, Served] = {}
guard = threading.Lock()
starting: dict[str, threading.Lock] = {}
ports = iter(range(8101, 9000))


def log(message: str) -> None:
    print(message, flush=True)


def active_version(project: str) -> int:
    key = json.dumps({"PK": {"S": f"PROJECT#{project}"}, "SK": {"S": "KNOWLEDGE#active"}})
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
            "Item.version.N",
            "--output",
            "text",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if not found or found == "None":
        raise LookupError(f"{project} has no active knowledge")
    return int(found)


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
    folder = f"{KNOWLEDGE}/{project}/v{version:04d}"
    os.makedirs(folder, exist_ok=True)
    prefix = f"s3://{BUCKET}/projects/{project}/knowledge/v{version:04d}"
    for name in FILES:
        subprocess.run(
            ["aws", "s3", "cp", "--only-show-errors", f"{prefix}/{name}", f"{folder}/{name}"],
            check=True,
        )
    with open(f"{folder}/ontop.properties", "w", encoding="utf-8") as properties:
        properties.write(PROPERTIES)
    port = next(ports)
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


def stop(old: Served) -> None:
    old.process.terminate()
    try:
        old.process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        old.process.kill()
    shutil.rmtree(f"{KNOWLEDGE}/{old.project}/v{old.version:04d}", ignore_errors=True)
    log(f"stopped {old.project} v{old.version}")


def endpoint(project: str) -> Served:
    """The live process for the project's active version, started when there is none."""
    with guard:
        lock = starting.setdefault(project, threading.Lock())
    with lock:
        current = served.get(project)
        now = time.monotonic()
        if current and current.process.poll() is None and now - current.checked < FRESH_SECONDS:
            current.used = now
            return current
        version = active_version(project)
        if current and current.process.poll() is None and current.version == version:
            current.checked = current.used = now
            return current
        fresh = start(project, version)
        with guard:
            served[project] = fresh
            idle = sorted(served.values(), key=lambda s: s.used)
            evicted = idle[: max(0, len(served) - MOST)]
            for old in evicted:
                served.pop(old.project, None)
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
        if not project or not query:
            self.send_error(400, "project and query are required")
            return
        try:
            target = endpoint(project)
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
