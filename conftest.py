"""What every test of the suite runs with.

No GIT_* variable. A commit hook runs tests with the repository's GIT_DIR and
GIT_INDEX_FILE set (a worktree's: its config is the shared repository's), and a test's
git in a temporary directory would act on that repository: one such `git init` marked it
bare (2026-09-28).

No network, and fake AWS credentials. A test that reached AWS asked with the machine's
own profile (a pipeline test went on to STS, 2026-09-30): its outcome was the
machine's, and a call a mock should have answered went out unseen. Every test has fake
credentials and no profile or Bedrock key, and a connection to anywhere but this
machine fails. A test that must call out says so: @pytest.mark.network.

A temporary directory of its own for every run (basetemp), removed at its end. Runs of
several sessions shared pytest's one per-user root, and one run's cleanup removed
another's numbered directory under it (2026-09-30): a run given --basetemp keeps it.
"""

import functools
import gc
import os
import shutil
import socket
import sys
import tempfile
from collections import Counter

import pytest


def own_basetemp(config) -> str | None:
    """A directory no other run shares, unless the run was given one; None then."""
    if config.option.basetemp:
        return None
    made = tempfile.mkdtemp(prefix=f"knoria-pytest-{os.getpid()}-")
    config.option.basetemp = made
    return made


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    # Before pytest's own tmp_path factory reads the option.
    config._knoria_basetemp = own_basetemp(config)
    config.addinivalue_line("markers", "network: the test calls out; the network guard is off")


def pytest_collection_finish(session):
    """What collection imported (the packages, their models' schemas: some 600 000 objects)
    lives to the end of the run: a full collection need not walk it again. An analysis
    collects fully once a round (process_memory.release), as a warm Lambda should, and in
    a test process each walked it all: half of the API tests' time here, more on CI's
    runner. Frozen, it is left out of every collection that follows (gc.freeze)."""
    gc.collect()
    gc.freeze()


# What names the machine's own AWS. Taken out as the suite starts, before any module is
# collected: a module making a client as it is imported reads the environment then, and
# failed where the profile does not exist (CI, 2026-09-30). A test marked network gets
# them back.
_MACHINE_AWS = {
    name: os.environ.pop(name)
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_BEARER_TOKEN_BEDROCK")
    if name in os.environ
}


# The skips CI may have, by reason (or its start): an opt-in run (the oracle), a case its
# own shape rules out, data kept off the repository. Any other skip in CI fails the run:
# a gate that passes because it did not run (the link benchmark's TPC-H cases, skipped
# where DuckDB's extension was not installed, 2026-09-30).
CI_SKIPS = (
    "the M0 oracle runs with KNORIA_ORACLE=1",
    "the oracle runs with KNORIA_ORACLE=1",
    "Athena runs with KNORIA_ATHENA=1",
    "not single-table: ",
    "the live corpus is local only",
)
_skipped: Counter[str] = Counter()


def pytest_runtest_logreport(report):
    if report.skipped and isinstance(report.longrepr, tuple):
        _skipped[str(report.longrepr[2]).removeprefix("Skipped: ")] += 1


def pytest_terminal_summary(terminalreporter):
    if not _skipped:
        return
    terminalreporter.section("skipped, by reason")
    for reason, count in _skipped.most_common():
        terminalreporter.line(f"{count} {reason}")
    if os.environ.get("CI"):
        for reason in _unexpected():
            terminalreporter.line(f"skipped in CI for a reason not named in CI_SKIPS: {reason}")


def _unexpected() -> list[str]:
    return [r for r in _skipped if not r.startswith(CI_SKIPS)]


def pytest_sessionfinish(session):
    if os.environ.get("CI") and _unexpected() and session.exitstatus == 0:
        session.exitstatus = 1


_THIS_MACHINE = {"127.0.0.1", "::1", "localhost", "0.0.0.0"}


class NetworkClosed(RuntimeError):
    """Not an OSError: a client's retries on a connection error must not hide it."""


@pytest.fixture(autouse=True)
def _no_git_environment(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def _no_network(request, monkeypatch):
    if request.node.get_closest_marker("network"):
        for name, value in _MACHINE_AWS.items():
            monkeypatch.setenv(name, value)
        return
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_BEARER_TOKEN_BEDROCK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", os.environ.get("AWS_DEFAULT_REGION", "ap-northeast-2"))
    connect, connect_ex = socket.socket.connect, socket.socket.connect_ex

    def local(sock: socket.socket, address: object) -> None:
        if sock.family == getattr(socket, "AF_UNIX", None):
            return
        host = address[0] if isinstance(address, tuple) else address
        if host not in _THIS_MACHINE:
            raise NetworkClosed(f"the network is closed to tests: {host} (@pytest.mark.network)")

    def guarded(sock, address):
        local(sock, address)
        return connect(sock, address)

    def guarded_ex(sock, address):
        local(sock, address)
        return connect_ex(sock, address)

    resolve = socket.getaddrinfo

    def resolved(host, *args, **kwargs):
        # Refused before a name is looked up: a lookup is the network too.
        if host not in _THIS_MACHINE and host is not None:
            raise NetworkClosed(f"the network is closed to tests: {host} (@pytest.mark.network)")
        return resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_ex)
    monkeypatch.setattr(socket, "getaddrinfo", resolved)


@pytest.fixture(autouse=True)
def _no_app_kept_by_fastapi():
    """FastAPI keeps what each dependency callable is (sync, generator, coroutine) in
    module-level caches of 4096 entries, keyed by the callable. An app's dependencies are
    bound to its own objects (AgentBinding.projects), so every test's app stayed reachable
    from them, and with it its stores and runner: the suite kept hundreds of apps, and
    each full collection (process_memory.release in every analysis) walked them all. The
    test-others job grew past its 1 h 40 m on CI (2026-10-28), pytest's own collections at
    its end taking 20 minutes of it. A deployed process makes one app."""
    yield
    models = sys.modules.get("fastapi.dependencies.models")
    for value in vars(models).values() if models else ():
        if isinstance(value, functools._lru_cache_wrapper):
            value.cache_clear()


def pytest_unconfigure(config):
    made = getattr(config, "_knoria_basetemp", None)
    if made:
        shutil.rmtree(made, ignore_errors=True)
