"""CI's jobs (.gitlab-ci.yml) run what `mise run ci` runs (mise.toml), split, none left out;
the nightly's run only in a scheduled pipeline."""

import os
import re
import shlex
import signal
import subprocess
import sys
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[2]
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
    """The test ids a part's pytest command collects, as that part's pytest would."""
    command = command.split("&& ", 1)[-1]
    # The results file is named by the time it ran: $(date ...), spaces inside.
    command = re.sub(r"--junitxml=(\$\([^)]*\)|\S)+", "", command)
    args = shlex.split(command)
    assert args[:3] == ["uv", "run", "pytest"], command
    # This interpreter's pytest, run itself (no shell between: a shell killed at the time
    # limit leaves its pytest holding the pipes, and the wait never ends), in a process
    # group of its own, with the part's own options alone (CI's PYTEST_ADDOPTS would
    # change the lines read). One that stalls writes its stack (faulthandler) and fails
    # here, named, its output shown: since 71d4a77d this collection never ended in CI.
    argv = [sys.executable, "-m", "pytest", "--collect-only", "-p", "no:cacheprovider"]
    # The paths the shell would have expanded (test_[a-l]*.py), in its order.
    given = [
        part
        for arg in args[3:]
        for part in (
            sorted(str(p.relative_to(ROOT)) for p in ROOT.glob(arg))
            if not arg.startswith("-") and any(ch in arg for ch in "*?[")
            else [arg]
        )
    ]
    argv += ["-o", "faulthandler_timeout=240", *given]
    env = {k: v for k, v in os.environ.items() if k != "PYTEST_ADDOPTS"}
    child = subprocess.Popen(
        argv,
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    try:
        out, _ = child.communicate(timeout=600)
    except subprocess.TimeoutExpired:
        os.killpg(child.pid, signal.SIGKILL)
        out, _ = child.communicate()
        raise AssertionError(
            f"collecting {command!r} did not end in 600 s:\n{out[-12000:]}"
        ) from None
    assert child.returncode == 0, out[-4000:]
    return [line for line in out.splitlines() if "::" in line]


def test_the_python_parts_are_the_root_run_each_test_once():
    parts = ["test-core-a", "test-core-b", "test-others"]
    assert leaves("test") == {*parts, "test-js"}
    each = [test for part in parts for test in collected(steps(part)[0])]
    whole = collected("uv run pytest -q")
    assert len(each) == len(set(each)), "a test runs in two parts"
    assert sorted(each) == sorted(whole)


# The nightly (a pipeline schedule of main, docs/RUNBOOK.md): oracle 10k and the full
# mutation run, in scheduled pipelines only, the gate in none of them.
SCHEDULE = '$CI_PIPELINE_SOURCE == "schedule"'
NIGHTLY = {"oracle-10k", "mutation"}


def ci_config() -> dict:
    return yaml.safe_load((ROOT / ".gitlab-ci.yml").read_text())


def job(config: dict, name: str) -> dict:
    """A job with what it extends merged under it, as GitLab merges `extends` (hashes
    deeply, anything else replaced)."""

    def merged(base: dict, over: dict) -> dict:
        out = dict(base)
        for key, value in over.items():
            both = isinstance(value, dict) and isinstance(base.get(key), dict)
            out[key] = merged(base[key], value) if both else value
        return out

    found = config[name]
    parents = found.get("extends", [])
    out: dict = {}
    for parent in [parents] if isinstance(parents, str) else parents:
        out = merged(out, job(config, parent))
    return merged(out, {k: v for k, v in found.items() if k != "extends"})


def jobs(config: dict) -> list[str]:
    named = [k for k, v in config.items() if not k.startswith(".") and isinstance(v, dict)]
    return [k for k in named if "script" in job(config, k)]


def test_the_nightly_runs_in_a_scheduled_pipeline_only_and_the_gate_never_there():
    config = ci_config()
    assert set(jobs(config)) >= NIGHTLY
    for name in jobs(config):
        rules = job(config, name)["rules"]
        if name in NIGHTLY:
            # Never a push's or a merge request's: only a schedule's.
            assert rules == [{"if": SCHEDULE}], name
        else:
            # The gate first refuses a schedule, before any rule could take it.
            assert rules[0] == {"if": SCHEDULE, "when": "never"}, name
            assert all("schedule" not in r["if"] for r in rules[1:]), name


def test_the_mutation_shards_hold_every_plan_module_once():
    [shards] = job(ci_config(), "mutation")["parallel"]["matrix"]
    named = [m for group in shards["MODULES"] for m in group.split(",")]
    plan = sorted(p.stem for p in (ROOT / "packages/core/query/plan").glob("*.py"))
    assert len(named) == len(set(named)), "a module in two shards"
    assert sorted(named) == plan


def test_the_nightly_reads_the_baseline_and_keeps_its_results():
    config = ci_config()
    oracle, mutation = job(config, "oracle-10k"), job(config, "mutation")
    assert oracle["variables"]["KNORIA_ORACLE"] == "1"
    assert oracle["variables"]["KNORIA_ORACLE_EXAMPLES"] == "10000"
    run = " ".join(oracle["script"])
    assert "pytest" in run and "packages/core/tests/oracle" in run and "exit $status" in run
    run = " ".join(mutation["script"])
    # Each shard's modules in a fresh mutants/, at or above the baseline; never written.
    assert 'mutation_gate.py --modules "$MODULES"' in run and "exit $status" in run
    assert run.index("rm -rf packages/mutants") < run.index("mutation_gate.py")
    assert "--raise-baseline" not in (ROOT / ".gitlab-ci.yml").read_text()
    for kept in (oracle, mutation):
        assert kept["artifacts"]["when"] == "always"
        assert "docs/local/nightly/" in kept["artifacts"]["paths"]
    assert {"packages/mutants/survivors.txt", "packages/mutants/core/query/plan/*.meta"} <= set(
        mutation["artifacts"]["paths"]
    )


def test_a_scheduled_pipeline_is_no_verdict_of_the_gate(monkeypatch, capsys):
    """ci_status reads main's pipelines; the nightly's (source schedule) run none of the
    gate's jobs, so neither its success nor its failure is a commit's verdict."""
    import json
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import ci_status

    found = [
        {"status": "failed", "sha": "b", "source": "schedule"},
        {"status": "success", "sha": "a", "source": "schedule"},
        {"status": "success", "sha": "c", "source": "push"},
    ]
    monkeypatch.setattr(ci_status, "token", lambda: "t")

    def run(command, **_):
        sha = next((p.split("sha=")[1].split("&")[0] for p in command if "sha=" in p), None)
        listed = [p for p in found if sha is None or p["sha"] == sha]
        return subprocess.CompletedProcess(command, 0, json.dumps(listed), "")

    monkeypatch.setattr(ci_status.subprocess, "run", run)
    assert ci_status.main(["last"]) == 0
    assert capsys.readouterr().out == "success c\n"
    assert ci_status.main(["green", "a"]) == 1
    assert ci_status.main(["green", "c"]) == 0
