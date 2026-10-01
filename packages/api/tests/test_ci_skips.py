"""A gate that passes because it did not run: in CI (CI set, as GitHub and GitLab set
it), a test skipped for a reason the root conftest does not name fails the run; every
run says how many were skipped, and why."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[3]


def _run(tmp_path: Path, reason: str, ci: bool) -> subprocess.CompletedProcess[str]:
    module = tmp_path / "test_skipping.py"
    module.write_text(
        f"import pytest\n\ndef test_skipped():\n    pytest.skip({reason!r})\n\n"
        "def test_run():\n    assert True\n",
        encoding="utf-8",
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "CI"}
    env["PYTHONPATH"] = str(ROOT)
    if ci:
        env["CI"] = "true"
    return subprocess.run(
        [
            *(sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "conftest"),
            *("--rootdir", str(tmp_path), str(module)),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_a_skip_ci_does_not_expect_fails_it_and_is_named(tmp_path):
    done = _run(tmp_path, "DuckDB's tpch extension", ci=True)
    assert done.returncode == 1, done.stdout[-1500:]
    assert "skipped in CI for a reason not named" in done.stdout
    assert "DuckDB's tpch extension" in done.stdout


def test_a_skip_ci_expects_passes(tmp_path):
    done = _run(tmp_path, "the oracle runs with KNORIA_ORACLE=1", ci=True)
    assert done.returncode == 0, done.stdout[-1500:]
    assert "1 the oracle runs with KNORIA_ORACLE=1" in done.stdout


def test_off_ci_a_skip_is_counted_not_failed(tmp_path):
    done = _run(tmp_path, "DuckDB's tpch extension", ci=False)
    assert done.returncode == 0, done.stdout[-1500:]
    assert "1 DuckDB's tpch extension" in done.stdout
