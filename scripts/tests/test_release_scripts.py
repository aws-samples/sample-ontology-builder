"""Release gates run against fake commands; no merge, deploy or evaluation reaches a service."""

import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
CANDIDATE = "a" * 40
BASE = "b" * 40
RECORD = "c" * 40
MERGED = "d" * 40

# Unknown invocations fail. Only the shell, and our own fakes, may be executed by a fake.
FAKE = r"""
import json
import os
import subprocess
import sys
from pathlib import Path

command = Path(sys.argv[0]).name
args = sys.argv[1:]
settings = json.loads(os.environ["FAKE_SETTINGS"])
root = Path(os.environ["FAKE_ROOT"])
cwd = Path.cwd()
a, b, c, d = (letter * 40 for letter in "abcd")
with open(os.environ["FAKE_TRACE"], "a") as trace:
    trace.write(json.dumps([command, args, str(cwd)]) + "\n")

def done(text="", code=0):
    if text:
        print(text)
    sys.exit(code)

def child(argv):
    done(code=subprocess.run(argv).returncode)

if command == "mise":
    if args[:2] == ["exec", "--"]:
        child(args[2:])
    if args[0] == "run" and args[1] in ("lint", "deploy-app"):
        if args[1] == "lint" and settings.get("move_head"):
            (cwd / ".fake-head").write_text(c)
        if args[1] == "lint" and settings.get("lint_log"):
            print(settings["lint_log"])
        done(code=settings.get(args[1], 0))
elif command == "lockf":
    child(args[2:])
elif command == "ci_status":
    if args == ["last"]:
        done(settings.get("ci", "success " + b), settings.get("ci_unread", 0))
    if args == ["green", c] or args == ["green", a]:
        done(code=settings.get("ci_green", 0))
elif command == "uv":
    if args[0] == "sync":
        done()
    if args[0] == "run":
        args = [arg for arg in args[1:] if arg != "-q"]
        if args[0] == "mypy":
            done(code=settings.get("mypy", 0))
        if args[:2] == ["python", "scripts/ci_status.py"]:
            child(["ci_status", *args[2:]])
        if args[:2] == ["python", "scripts/precommit.py"]:
            done(code=settings.get("hook", 0))
        if args[:2] == ["python", "-c"] and "bundled_id" in args[2]:
            done("b" * 64)
        if args[:2] == ["python", "scripts/rollback_check.py"]:
            done("object read", settings.get("rollback", 0))
        if args[:2] == ["python", "scripts/release/progress_union.py"]:
            child([sys.executable, *args[1:]])
        if args[:3] == ["python", "scripts/release/ops_deployed.py", "evaluate"]:
            out = Path(args[args.index("--out") + 1])
            failed = settings.get("eval_fail") in ("all", out.stem)
            if settings.get("retry") == out.stem and not out.with_suffix(".attempt").exists():
                out.with_suffix(".attempt").touch()
                failed = True
            if not settings.get("no_report") and (not failed or settings.get("failed_report")):
                out.write_text("{}")
            done("Error" if failed else "v2 QuerySpec 3/3", 1 if failed else 0)
elif command == "pnpm":
    if "diff" in args:
        done(settings.get("cdk_diff", ""), settings.get("cdk_error", 0))
    if args[0] in ("install", "--filter"):
        done()
elif command == "git":
    if args == ["rev-parse", "--show-toplevel"]:
        done(str(root))
    if args == ["branch", "--show-current"]:
        done(settings.get("branch", "main"))
    if args[0] == "status":
        done(" M dirty" if settings.get("dirty") else "")
    if args[0] == "fetch":
        done()
    if args[0] == "checkout":
        (cwd / ".fake-head").write_text(a)
        if settings.get("drop_context"):
            (cwd / "packages/infra/cdk.context.json").unlink()
        done()
    if args[0] == "rev-parse":
        ref = args[-1].removesuffix("^{commit}")
        if ref == "--git-common-dir":
            done(str(root / ".git"))
        if ref in ("candidate", a):
            done(a)
        if ref in ("record", c):
            done(c)
        if ref in ("origin/main", "main"):
            done(b)
        if ref == "HEAD":
            head = cwd / ".fake-head"
            done(head.read_text() if head.exists() else b)
        if ref == "MERGE_HEAD":
            done(a)
        if ref == "waiting":
            done("e" * 40)
    if args[0] == "merge-base":
        key = "old_red" if args[2] == "3cb63edd" else "off_main"
        done(code=settings.get(key, 0))
    if args[0] == "rev-list":
        done(settings.get("parents", f"{c} {b} {a}"))
    if args[0] == "merge-tree":
        done("tree", 1 if settings.get("queue_break") and args[2] == "trial" else 0)
    if args[0] == "commit-tree":
        done("trial")
    if args[0] == "merge":
        done()
    if args[0] == "commit":
        if not settings.get("commit_fail"):
            (cwd / ".fake-head").write_text(d)
        done(code=settings.get("commit_fail", 0))
    if args[:2] == ["diff", "--quiet"]:
        done(code=settings.get("lockfiles", 0))
    if args == ["push", "-q", "origin", "main"]:
        done(code=settings.get("push_fail", 0))
done("UNEXPECTED FAKE CALL: " + command + " " + repr(args), 97)
"""


class ReleaseWorld:
    def __init__(self, folder):
        self.root = folder / "repo with spaces"
        self.root.mkdir()
        self.bin = folder / "bin"
        self.bin.mkdir()
        self.trace = folder / "trace.jsonl"
        self.trace.touch()
        self.deploy = folder / "deploy with spaces"
        self.deploy.mkdir()
        self.eval = folder / "eval with spaces"
        self.eval.mkdir()
        (self.deploy / "packages/infra").mkdir(parents=True)
        (self.deploy / "local.env").write_text("KNORIA_SPLIT_QUESTIONS=1\n")
        (self.deploy / "packages/infra/cdk.context.json").write_text('{"cached": true}')
        (self.root / "docs/local/ops").mkdir(parents=True)
        (self.root / ".git/knoria").mkdir(parents=True)
        (self.root / "scripts").mkdir()
        shutil.copytree(ROOT / "scripts/release", self.root / "scripts/release")
        shutil.copy(ROOT / "scripts/merge_queue.sh", self.root / "scripts/merge_queue.sh")
        (self.root / "scripts/precommit.py").write_text("# --range\n")
        self.write_config()
        for name in ("git", "mise", "uv", "pnpm", "lockf", "ci_status"):
            tool = self.bin / name
            tool.write_text(f"#!{sys.executable}\n" + FAKE)
            tool.chmod(0o755)

    def write_config(self):
        (self.root / "docs/local/ops/n3.env").write_text(
            "KNORIA_N3_PROJECT=synthetic-primary\n"
            "KNORIA_N3_GOLD='fixture primary.jsonl'\n"
            "KNORIA_N3_CUSTOMER_GOLD=fixture-second.jsonl\n"
            "KNORIA_N3_PARALLEL_PROJECT=synthetic-parallel\n"
            "KNORIA_N3_PARALLEL_GOLD=fixture-parallel.jsonl\n"
            "KNORIA_N3_PARALLEL_VERSION=7\n"
        )

    def run(self, script, *args, settings=None, env=None):
        clean = {key: value for key, value in os.environ.items() if not key.startswith("KNORIA_")}
        return subprocess.run(
            ["bash", str(self.root / "scripts/release" / script), *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=30,
            env={
                **clean,
                "PATH": f"{self.bin}:{os.environ['PATH']}",
                "FAKE_ROOT": str(self.root),
                "FAKE_TRACE": str(self.trace),
                "FAKE_SETTINGS": json.dumps(settings or {}),
                "KNORIA_DEPLOY_TREE": str(self.deploy),
                "KNORIA_EVAL_TREE": str(self.eval),
                "TMPDIR": str(self.root),
                **(env or {}),
            },
        )

    def calls(self, command):
        return [
            args
            for name, args, _cwd in map(json.loads, self.trace.read_text().splitlines())
            if name == command
        ]


@pytest.fixture
def world(tmp_path):
    return ReleaseWorld(tmp_path)


def test_freeze_refuses_before_fetch_or_ci(world):
    (world.root / "docs/local/ops/freeze").write_text("history rewrite")
    done = world.run("merge-one.sh", "candidate", "feature")
    assert done.returncode == 9 and "FROZEN" in done.stdout
    assert world.calls("git") == [["rev-parse", "--show-toplevel"]]
    assert not world.calls("ci_status")


@pytest.mark.parametrize("settings", [{"ci": "failed " + BASE}, {"ci_unread": 1}])
def test_red_or_unread_ci_refuses_even_with_override(world, settings):
    done = world.run(
        "merge-one.sh", "candidate", "feature", settings=settings, env={"KNORIA_CI_RED_OK": "fix"}
    )
    assert done.returncode == 4
    assert not any(call[0] in ("merge", "commit", "push") for call in world.calls("git"))


def test_only_red_before_the_python_fix_can_be_overridden(world):
    done = world.run(
        "merge-one.sh",
        "candidate",
        "feature",
        settings={"ci": "failed " + BASE, "old_red": 1},
        env={"KNORIA_CI_RED_OK": "historical build"},
    )
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize("settings,code", [({"hook": 1}, 2), ({"queue_break": True}, 6)])
def test_range_and_queue_refuse_before_merge(world, settings, code):
    (world.root / ".git/knoria/merge-queue").write_text("waiting next-unit\n")
    done = world.run("merge-one.sh", "candidate", "feature", settings=settings)
    assert done.returncode == code, done.stdout + done.stderr
    assert not any(call[0] in ("merge", "commit", "push") for call in world.calls("git"))


@pytest.mark.parametrize(
    "settings", [{"lint": 1}, {"rollback": 1}, {"move_head": True}, {"commit_fail": 1}]
)
def test_local_failure_never_pushes(world, settings):
    done = world.run("merge-one.sh", "candidate", "feature", settings=settings)
    assert done.returncode != 0
    assert not any(call[0] == "push" for call in world.calls("git"))


def test_lint_failure_names_the_failed_step(world):
    log = "[lint] $ uv run ruff check .\nAll checks passed!\n[lint] $ uv run mypy\nerror: x\n"
    done = world.run("merge-one.sh", "candidate", "feature", settings={"lint": 1, "lint_log": log})
    assert done.returncode == 1
    assert "LINT FAILED at: uv run mypy" in done.stdout
    assert "error: x" in done.stdout
    assert not any(call[0] == "push" for call in world.calls("git"))


def test_merge_keeps_gate_order_hooks_and_exact_commit(world):
    queue = world.root / ".git/knoria/merge-queue"
    queue.write_text(f"# accepted\n{CANDIDATE} feature\nwaiting next-unit\n")
    done = world.run(
        "merge-one.sh", "candidate", "feature/quoted'$(touch injected)", settings={"lockfiles": 1}
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert ["merge", "--no-ff", "--no-commit", CANDIDATE] in world.calls("git")
    assert world.calls("mise") == [
        ["exec", "--", "uv", "run", "-q", "python", "scripts/ci_status.py", "last"],
        [
            "exec",
            "--",
            "uv",
            "run",
            "python",
            "scripts/precommit.py",
            "--range",
            f"HEAD..{CANDIDATE}",
        ],
        ["exec", "--", "pnpm", "install", "--frozen-lockfile"],
        ["exec", "--", "uv", "sync", "--frozen", "-q"],
        # mypy once, as a step of lint (mise.toml), not again before it.
        ["run", "lint"],
        ["exec", "--", "uv", "run", "python", "scripts/rollback_check.py"],
    ]
    assert ["push", "-q", "origin", "main"] in world.calls("git")
    assert queue.read_text() == "# accepted\nwaiting next-unit\n"
    assert not (world.root / "injected").exists()


@pytest.mark.parametrize(
    "parents,off_main",
    [
        (f"{RECORD} {BASE} {MERGED}", 0),
        (f"{RECORD} {CANDIDATE}", 0),
        (f"{RECORD} {BASE} {CANDIDATE}", 1),
    ],
)
def test_ci_of_record_must_be_a_merge_on_main_with_candidate_as_parent(world, parents, off_main):
    done = world.run(
        "deploy-release.sh",
        "candidate",
        settings={"parents": parents, "off_main": off_main},
        env={"KNORIA_CI_OF_RECORD": RECORD},
    )
    assert done.returncode == 2
    assert "CI OF RECORD" in done.stdout
    assert not world.calls("ci_status")
    assert not any(call[0] == "checkout" for call in world.calls("git"))


@pytest.mark.parametrize(
    "settings,code",
    [
        ({"ci_green": 1}, 2),
        ({"dirty": True}, 9),
        ({"cdk_diff": "IAM Statement Changes"}, 3),
        ({"cdk_diff": "IAM Policy Changes"}, 3),
        ({"cdk_diff": "[~] AWS::Lambda::Function Worker W\n ├─ [~] .KNORIA_SPLIT_QUESTIONS:"}, 4),
        (
            {
                "cdk_diff": "[~] AWS::Lambda::Function Worker W\n"
                " └─ [-] Removed: .KNORIA_SPLIT_QUESTIONS"
            },
            4,
        ),
        (
            {
                "cdk_diff": "[~] AWS::Lambda::Function Mcp M\n"
                " ├─ [-] Removed: .KNORIA_SPEC_ENGINE\n"
                " └─ [-] Removed: .KNORIA_SPLIT_QUESTIONS\n"
                "[~] AWS::Lambda::Function Worker W\n"
                " └─ [~] .KNORIA_SPLIT_QUESTIONS:"
            },
            4,
        ),
        ({"cdk_diff": "[-] AWS::Cognito::UserPool Pool"}, 5),
        ({"cdk_diff": "[~] AWS::Cognito::UserPool Pool replace"}, 5),
        ({"cdk_diff": "[~] AWS::Cognito::UserPool Pool"}, 5),
        ({"cdk_error": 1}, 1),
    ],
)
def test_deploy_gates_stop_before_deploy_app(world, settings, code):
    done = world.run("deploy-release.sh", "candidate", settings=settings)
    assert done.returncode == code, done.stdout + done.stderr
    assert ["run", "deploy-app"] not in world.calls("mise")


def test_a_function_that_stops_answering_takes_its_split_flag_with_it(world):
    # 2026-10-10: the MCP function handed its questions to a worker of its own, dropping
    # the question engine and the split flag together; the answering functions kept theirs.
    diff = (
        "[~] AWS::Lambda::Function Mcp M\n"
        " ├─ [-] Removed: .KNORIA_SPEC_ENGINE\n"
        " └─ [-] Removed: .KNORIA_SPLIT_QUESTIONS\n"
        "[~] AWS::Lambda::Function Worker W\n"
        " └─ [~] .KNORIA_COMMIT:"
    )
    done = world.run("deploy-release.sh", "candidate", settings={"cdk_diff": diff})
    assert done.returncode == 0, done.stdout + done.stderr
    assert world.calls("mise")[-1] == ["run", "deploy-app"]


def test_deploy_checks_record_then_locks_checkout_and_preserves_context(world):
    done = world.run(
        "deploy-release.sh",
        "candidate",
        settings={"drop_context": True},
        env={"KNORIA_CI_OF_RECORD": "record"},
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert world.calls("ci_status") == [["green", RECORD]]
    assert (world.deploy / "packages/infra/cdk.context.json").read_text() == '{"cached": true}'
    commands = [
        (name, args[0])
        for name, args, _cwd in map(json.loads, world.trace.read_text().splitlines())
    ]
    assert commands.index(("lockf", "-k")) < commands.index(("git", "checkout"))
    assert world.calls("pnpm") == [
        ["install", "--frozen-lockfile"],
        ["--filter", "@knoria/web", "build"],
        ["exec", "cdk", "diff", "Knoria-App", "--exclusively"],
    ]
    assert world.calls("mise")[-1] == ["run", "deploy-app"]


def test_missing_split_flag_refuses(world):
    (world.deploy / "local.env").write_text("")
    done = world.run("deploy-release.sh", "candidate")
    assert done.returncode == 9 and "lost the split line" in done.stdout
    assert not world.calls("pnpm")


def test_cognito_replacement_has_no_override(world):
    done = world.run(
        "deploy-release.sh",
        "candidate",
        settings={"cdk_diff": "[-] AWS::Cognito::UserPool Pool"},
        env={"KNORIA_COGNITO_READ": "read", "KNORIA_APPROVAL": "never"},
    )
    assert done.returncode == 5
    assert ["run", "deploy-app"] not in world.calls("mise")


def evaluations(world):
    return [args for args in world.calls("uv") if "evaluate" in args]


def test_postcheck_runs_nine_configured_evaluations_with_warmup(world):
    done = world.run("n3-parallel.sh", "test-run", "12")
    assert done.returncode == 0, done.stdout + done.stderr
    calls = evaluations(world)
    primary = [call for call in calls if "fixture primary.jsonl" in call]
    assert len(calls) == 9 and len(primary) == 3
    assert calls.index(primary[0]) < min(
        calls.index(call) for call in calls if "fixture-second.jsonl" in call
    )
    assert all(call[call.index("--version") + 1] == "12" for call in primary)
    assert len(list((world.eval / "docs/local/eval/test-run").glob("*.json"))) == 9


@pytest.mark.parametrize(
    "settings",
    [
        {"eval_fail": "primary-1"},
        {"eval_fail": "customer-2"},
        {"eval_fail": "parallel-3"},
        {"no_report": True},
        {"eval_fail": "all", "failed_report": True},
    ],
)
def test_postcheck_failed_children_or_missing_reports_fail_the_task(world, settings):
    out = world.eval / "docs/local/eval/test-run"
    out.mkdir(parents=True)
    for suite in ("primary", "customer", "parallel"):
        for number in (1, 2, 3):
            (out / f"{suite}-{number}.json").write_text('{"stale": true}')
    done = world.run("n3-parallel.sh", "test-run", "12", settings=settings)
    assert done.returncode == 1, done.stdout + done.stderr
    assert "POSTCHECK FAILED" in done.stdout and "DONE" not in done.stdout


def test_postcheck_retries_once(world):
    done = world.run("n3-parallel.sh", "test-run", "12", settings={"retry": "customer-2"})
    assert done.returncode == 0, done.stdout + done.stderr
    assert len(evaluations(world)) == 10


def test_missing_config_stops_without_evaluation(world):
    (world.root / "docs/local/ops/n3.env").unlink()
    done = world.run("n3-parallel.sh", "test-run", "12")
    assert done.returncode != 0 and not evaluations(world)


def test_mise_tasks_forward_arguments_and_lint_shell_when_available():
    tasks = tomllib.loads((ROOT / "mise.toml").read_text())["tasks"]
    assert tasks["release:merge"]["run"] == "bash scripts/release/merge-one.sh"
    assert tasks["release:deploy"]["run"] == "bash scripts/release/deploy-release.sh"
    assert tasks["release:postcheck"]["run"] == "bash scripts/release/n3-parallel.sh"
    assert "command -v shellcheck" in tasks["lint"]["run"][0]
    assert not (ROOT / "scripts/merge_one.sh").exists()


@pytest.mark.parametrize("theirs,code", [("| old |\n| theirs |\n", 0), ("| changed |\n", 1)])
def test_progress_union_keeps_both_appends_and_refuses_removed_base(tmp_path, theirs, code):
    path = tmp_path / "progress.md"
    text = (
        f"<<<<<<< HEAD\n| old |\n| ours |\n||||||| base\n| old |\n=======\n{theirs}>>>>>>> branch\n"
    )
    path.write_text(text)
    done = subprocess.run(
        [sys.executable, str(ROOT / "scripts/release/progress_union.py"), str(path)],
        capture_output=True,
        text=True,
    )
    assert done.returncode == code
    assert path.read_text() == ("| old |\n| ours |\n| theirs |\n" if code == 0 else text)


def test_postcheck_preserves_configured_report_names(world):
    config = world.root / "docs/local/ops/n3.env"
    with config.open("a") as output:
        output.write('KNORIA_N3_PRIMARY_STEM="first-v${version}"\n')
        output.write("KNORIA_N3_PARALLEL_STEM=second-v7\n")
        output.write("KNORIA_N3_CUSTOMER_STEM=third\n")
    done = world.run("n3-parallel.sh", "test-run", "12")
    assert done.returncode == 0, done.stdout + done.stderr
    assert {path.stem for path in (world.eval / "docs/local/eval/test-run").glob("*.json")} == {
        f"{stem}-{number}" for stem in ("first-v12", "second-v7", "third") for number in (1, 2, 3)
    }


def test_queue_override_cannot_hide_a_checker_failure(world):
    (world.root / "scripts/merge_queue.sh").write_text("#!/bin/bash\nexit 9\n")
    done = world.run(
        "merge-one.sh", "candidate", "feature", env={"KNORIA_QUEUE_OK": "accepted conflict"}
    )
    assert done.returncode == 9
    assert not any(call[0] in ("merge", "commit", "push") for call in world.calls("git"))
