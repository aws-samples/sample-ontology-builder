"""CI's jobs (.gitlab-ci.yml) run what `mise run ci` runs (mise.toml), split, none left out."""

import re
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).parents[4]
TASKS = tomllib.loads((ROOT / "mise.toml").read_text())["tasks"]
RUN_TASK = re.compile(r"^mise run (\S+)$")


def steps(name: str) -> list[str]:
    run = TASKS[name]["run"]
    return [run] if isinstance(run, str) else list(run)


def leaves(name: str) -> set[str]:
    """The tasks `mise run <name>` comes down to: a task made only of `mise run` steps is
    its steps' leaves; any other task is a leaf."""
    called = [RUN_TASK.match(step) for step in steps(name)]
    if not all(called):
        return {name}
    return set().union(*(leaves(m.group(1)) for m in called if m))


def ci_jobs_run() -> set[str]:
    text = (ROOT / ".gitlab-ci.yml").read_text()
    return set(re.findall(r"^\s*- mise run (\S+)\s*$", text, re.M))


def test_ci_jobs_run_every_task_the_local_gate_runs():
    wanted = leaves("ci")
    assert {"lint", "tree-check", "test-core-a", "test-js", "e2e"} <= wanted
    assert wanted <= ci_jobs_run()
    # Each job runs a part: one running the whole gate would run it twice.
    assert not {"ci", "test"} & ci_jobs_run()


def test_ci_jobs_install_with_the_setup_tasks_only():
    assert leaves("ci-setup") == {"ci-setup-node", "ci-setup-python", "ci-setup-browser"}
    installs = {t for t in ci_jobs_run() if t.startswith("ci-setup")}
    assert installs == leaves("ci-setup")


def collected(command: str) -> list[str]:
    """The test ids a part's pytest command collects (run by the shell, as mise runs it)."""
    command = command.split("&& ", 1)[-1]
    # The results file is named by the time it ran: $(date ...), spaces inside.
    command = re.sub(r"--junitxml=(\$\([^)]*\)|\S)+", "", command)
    # Each part's command says -q once: one id a line (-qq would print files).
    command = command.replace("uv run pytest", "uv run pytest --collect-only -p no:cacheprovider")
    out = subprocess.run(
        ["sh", "-c", command], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    return [line for line in out.splitlines() if "::" in line]


def test_the_python_parts_are_the_root_run_each_test_once():
    parts = ["test-core-a", "test-core-b", "test-others"]
    assert leaves("test") == {*parts, "test-js"}
    each = [test for part in parts for test in collected(steps(part)[0])]
    whole = collected("uv run pytest -q")
    assert len(each) == len(set(each)), "a test runs in two parts"
    assert sorted(each) == sorted(whole)
