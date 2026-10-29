"""CI's jobs (.gitlab-ci.yml) run what `mise run ci` runs (mise.toml), split, none left out;
the nightly's run only in a scheduled pipeline."""

import os
import re
import shlex
import subprocess
import sys
import tomllib
from collections.abc import Callable
from fnmatch import fnmatch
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
    """The tasks the jobs run: a task given a shard (`--shard=$E2E_SHARD`) is still run,
    its shards checked whole below."""
    text = (ROOT / ".gitlab-ci.yml").read_text()
    return set(re.findall(r"^\s*- mise run (\S+)(?: --shard=\$\w+)?\s*$", text, re.M))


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


def tree_test_files() -> list[str]:
    """Every test module the root run (`uv run pytest`) would collect, found by pytest's
    own rules (python_files, the norecursedirs pyproject.toml gives) without importing
    one: the parts are split by path, so a file is the unit each must hold once. Found,
    not collected: a collection of the whole tree outlasts CI's runner (2026-10-20)."""
    config = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["pytest"]
    skip = config["ini_options"]["norecursedirs"]
    found = []
    for folder, dirs, names in os.walk(ROOT):
        dirs[:] = sorted(d for d in dirs if not any(fnmatch(d, n) for n in skip))
        rel = os.path.relpath(folder, ROOT)
        for name in sorted(names):
            if fnmatch(name, "test_*.py") or fnmatch(name, "*_test.py"):
                found.append(name if rel == "." else f"{rel}/{name}")
    return found


def selects(command: str) -> Callable[[str], bool]:
    """Whether a part's pytest command (its paths, --ignore and --ignore-glob) runs the
    test file `path`: what the part would collect, read off the command."""
    command = command.split("&& ", 1)[-1]
    # The results file is named by the time it ran: $(date ...), spaces inside.
    command = re.sub(r"--junitxml=(\$\([^)]*\)|\S)+", "", command)
    args = shlex.split(command)
    assert args[:3] == ["uv", "run", "pytest"], command
    paths, ignored, globbed = [], [], []
    for arg in args[3:]:
        if arg.startswith("--ignore-glob="):
            globbed.append(arg.split("=", 1)[1])
        elif arg.startswith("--ignore="):
            ignored.append(arg.split("=", 1)[1].rstrip("/"))
        elif not arg.startswith("-"):
            paths.append(arg.rstrip("/"))

    def under(path: str, root: str) -> bool:
        return path == root or path.startswith(root + "/")

    def runs(path: str) -> bool:
        if any(under(path, i) for i in ignored) or any(fnmatch(path, g) for g in globbed):
            return False
        return not paths or any(under(path, p) or fnmatch(path, p) for p in paths)

    return runs


def test_the_python_parts_are_the_root_run_each_test_once():
    parts = ["test-core-a", "test-core-b", "test-others"]
    assert leaves("test") == {*parts, "test-js"}
    picks = {part: selects(steps(part)[0]) for part in parts}
    found = tree_test_files()
    assert len(found) > 100, found  # the walk found the tree's tests, not none
    for path in found:
        holding = [part for part, runs in picks.items() if runs(path)]
        assert len(holding) == 1, f"{path} runs in {holding or 'no part'}"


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


def test_the_browser_shards_run_every_spec_once():
    """e2e runs in jobs that each take a shard of it (Playwright's --shard=i/n): between
    them every shard from 1 to n, once, all of the same n."""
    config = ci_config()
    sharded = [
        n for n in jobs(config) if "mise run e2e --shard=$E2E_SHARD" in job(config, n)["script"]
    ]
    shards = sorted(
        (job(config, n)["variables"]["E2E_SHARD"] for n in sharded),
        key=lambda s: int(s.split("/")[0]),
    )
    assert shards, "no job runs e2e"
    total = {s.split("/")[1] for s in shards}
    assert len(total) == 1, shards
    [n] = total
    assert shards == [f"{i}/{n}" for i in range(1, int(n) + 1)]
    # No job runs it whole besides: a spec would run twice.
    assert not re.search(r"^\s*- mise run e2e\s*$", (ROOT / ".gitlab-ci.yml").read_text(), re.M)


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


def test_a_file_no_part_runs_or_two_parts_run_is_found():
    """The reading of a part's command the check above stands on: paths, globs, --ignore
    and --ignore-glob, as the shell and pytest would read them."""
    a = selects("uv run pytest -q pkg/tests/oracle pkg/tests/test_[a-l]*.py")
    b = selects(
        "uv run pytest -q pkg/tests --ignore=pkg/tests/oracle"
        " --ignore-glob='pkg/tests/test_[a-l]*.py'"
    )
    rest = selects("uv run pytest -q --ignore=pkg/tests")
    held = lambda path: [n for n, runs in {"a": a, "b": b, "rest": rest}.items() if runs(path)]  # noqa: E731
    assert held("pkg/tests/test_alpha.py") == ["a"]
    assert held("pkg/tests/oracle/test_cells.py") == ["a"]
    assert held("pkg/tests/test_zeta.py") == ["b"]
    assert held("apps/api/tests/test_api.py") == ["rest"]
    loose = selects("uv run pytest -q pkg/tests")
    assert [
        n for n, runs in {"loose": loose, "a": a}.items() if runs("pkg/tests/test_alpha.py")
    ] == ["loose", "a"]
    assert not any(runs("pkg/tests/test_zeta.py") for runs in (a, rest))
