"""The commit hook reuses a passed run of the same test modules over the same content
(scripts/precommit.py run_tests), and runs them on any change to what they read."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import precommit
finally:
    sys.path.pop(0)

ROOT = Path(__file__).parents[2]
TESTS = ["packages/core/tests/test_a.py"]


@pytest.fixture(autouse=True)
def _no_git_of_the_commit(monkeypatch):
    """Inside the commit hook git's environment names the repository being committed;
    the scratch repositories here see none of it."""
    for name in [n for n in os.environ if n.startswith("GIT_")]:
        monkeypatch.delenv(name)


@pytest.fixture
def repo(tmp_path):
    """A throwaway repository (never the shared one) with a source, a test and a lock."""
    root = tmp_path / "repo"
    (root / "packages/core/tests").mkdir(parents=True)
    (root / "packages/core/src").mkdir(parents=True)
    (root / "packages/core/src/a.py").write_text("A = 1\n")
    (root / "packages/core/tests/test_a.py").write_text("def test_a():\n    pass\n")
    (root / "uv.lock").write_text("lock 1\n")
    (root / ".gitignore").write_text("ignored/\n")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    return root


class Pytest:
    """A stand-in for `uv run pytest`: the exit code given, each call kept."""

    def __init__(self, code: int = 0):
        self.code, self.calls = code, []

    def __call__(self, argv, cwd):
        self.calls.append(argv)
        return subprocess.CompletedProcess(argv, self.code)


def key(repo, tests=TESTS, env=None, python="3.14.2"):
    return precommit.content_key(tests, repo, {} if env is None else env, python)


def test_the_key_is_the_same_for_the_same_modules_over_the_same_content(repo):
    assert key(repo) == key(repo)
    assert key(repo, ["b", "a"]) == key(repo, ["a", "b", "a"])


@pytest.mark.parametrize(
    "change",
    [
        "packages/core/src/a.py",  # a source the tests import
        "packages/core/tests/test_a.py",  # the test module itself
        "uv.lock",  # the locked dependencies
        "packages/apps/web/src/x.ts",  # anything else a test may read, new and untracked
    ],
)
def test_any_change_to_the_working_tree_changes_the_key(repo, change):
    before = key(repo)
    path = repo / change
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text((path.read_text() if path.exists() else "") + "# changed\n")
    assert key(repo) != before


def test_a_deleted_file_changes_the_key_and_an_ignored_one_does_not(repo):
    before = key(repo)
    (repo / "ignored").mkdir()
    (repo / "ignored/scratch.py").write_text("x = 1\n")
    assert key(repo) == before
    (repo / "packages/core/src/a.py").unlink()
    assert key(repo) != before


def test_other_modules_another_interpreter_or_other_settings_change_the_key(repo):
    before = key(repo)
    assert key(repo, ["packages/core/tests/test_b.py"]) != before
    assert key(repo, python="3.14.3") != before
    assert key(repo, env={"KNORIA_ORACLE": "1"}) != before
    assert key(repo, env={"CI": "true"}) != before
    # Settings no test reads, and the switch that forces a run, are no part of it.
    assert key(repo, env={"HOME": "/x", "KNORIA_HOOK_NO_CACHE": "1"}) == before


def test_a_passed_run_is_reused_for_the_same_content_and_said_so(repo, tmp_path, capsys):
    cache, pytest_ = tmp_path / "cache", Pytest()
    assert precommit.run_tests(TESTS, repo, cache, {}, pytest_) == 0
    assert len(pytest_.calls) == 1
    assert pytest_.calls[0][-1] == TESTS[0]
    capsys.readouterr()
    assert precommit.run_tests(TESTS, repo, cache, {}, pytest_) == 0
    assert len(pytest_.calls) == 1
    said = capsys.readouterr().out
    assert said.startswith("precommit: reused: 1 module(s) passed for this content at 20")


def test_a_change_after_the_pass_runs_them_again(repo, tmp_path):
    cache, pytest_ = tmp_path / "cache", Pytest()
    precommit.run_tests(TESTS, repo, cache, {}, pytest_)
    (repo / "packages/core/src/a.py").write_text("A = 2\n")
    precommit.run_tests(TESTS, repo, cache, {}, pytest_)
    assert len(pytest_.calls) == 2


def test_a_failed_run_is_never_reused(repo, tmp_path):
    cache, failing = tmp_path / "cache", Pytest(code=1)
    assert precommit.run_tests(TESTS, repo, cache, {}, failing) == 1
    assert precommit.run_tests(TESTS, repo, cache, {}, failing) == 1
    assert len(failing.calls) == 2
    assert not cache.exists() or not list(cache.iterdir())


def test_the_switch_runs_them_whatever_passed_before(repo, tmp_path):
    cache, pytest_ = tmp_path / "cache", Pytest()
    precommit.run_tests(TESTS, repo, cache, {}, pytest_)
    precommit.run_tests(TESTS, repo, cache, {"KNORIA_HOOK_NO_CACHE": "1"}, pytest_)
    assert len(pytest_.calls) == 2


def test_a_file_changed_while_the_tests_ran_is_not_remembered_as_passed(repo, tmp_path):
    cache = tmp_path / "cache"

    def edits_while_running(argv, cwd):
        (repo / "packages/core/src/a.py").write_text("A = 3\n")
        return subprocess.CompletedProcess(argv, 0)

    assert precommit.run_tests(TESTS, repo, cache, {}, edits_while_running) == 0
    pytest_ = Pytest()
    precommit.run_tests(TESTS, repo, cache, {}, pytest_)
    assert len(pytest_.calls) == 1


def test_the_passed_runs_are_ones_every_worktree_shares_and_git_never_holds():
    common = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert precommit.passed_runs(ROOT) == Path(common) / "knoria" / "test-cache"


def test_told_to_skip_the_tests_it_runs_none_and_says_so():
    assert precommit.tests_skipped(TESTS, {}) is None
    assert precommit.tests_skipped(TESTS, {precommit.SKIP_TESTS: "0"}) is None
    said = precommit.tests_skipped(TESTS, {precommit.SKIP_TESTS: "1"})
    assert said and "1 test module(s) not run here" in said
