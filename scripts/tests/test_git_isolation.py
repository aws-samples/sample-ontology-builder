"""A test's git never reaches the repository it runs in. A commit hook runs the suite with
that repository's GIT_DIR and GIT_INDEX_FILE set: a test's `git init` in a temporary
directory then marked the shared repository bare (2026-09-28)."""

import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).parents[2]


def _git(*args: str) -> None:
    subprocess.run(["git", *args], check=True, capture_output=True, env={"PATH": "/usr/bin:/bin"})


def _shared(tmp_path: Path) -> Path:
    """A repository and a worktree of it: the hook of a commit in the worktree runs with
    GIT_DIR at the worktree's admin folder, whose config is the repository's."""
    shared = tmp_path / "shared"
    _git("init", "-q", str(shared))
    _git(
        "-C",
        str(shared),
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "x",
    )
    _git("-C", str(shared), "worktree", "add", "-q", str(tmp_path / "wt"), "-b", "wt")
    return shared / ".git" / "worktrees" / "wt"


def _run_as_the_hook(tmp_path: Path, git_dir: Path, *extra: str) -> None:
    test = tmp_path / "t" / "test_inits.py"
    test.parent.mkdir()
    # The suite's own guard, as the repository's tests see it (the root conftest).
    (test.parent / "conftest.py").write_text((ROOT / "conftest.py").read_text())
    test.write_text(
        textwrap.dedent(
            """
            import subprocess

            def test_inits_a_repository_of_its_own(tmp_path):
                subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
            """
        )
    )
    env = {
        "PATH": "/usr/bin:/bin",
        "GIT_DIR": str(git_dir),
        "GIT_INDEX_FILE": str(git_dir / "index"),
    }
    subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *extra, str(test)],
        cwd=test.parent,
        env=env,
        check=True,
        capture_output=True,
    )


def _bare(git_dir: Path) -> str:
    config = git_dir.parents[1] / "config"  # the repository's, shared by its worktrees
    found = subprocess.run(
        ["git", "config", "--file", str(config), "--get", "core.bare"],
        capture_output=True,
        text=True,
    )
    return found.stdout.strip()


def test_a_test_s_git_in_its_own_directory_leaves_the_hook_s_repository_as_it_was(tmp_path):
    git_dir = _shared(tmp_path)
    _run_as_the_hook(tmp_path, git_dir)
    assert _bare(git_dir) == "false"


def test_without_the_suite_s_guard_the_same_test_marks_the_hook_s_repository_bare(tmp_path):
    git_dir = _shared(tmp_path)
    _run_as_the_hook(tmp_path, git_dir, "--noconftest")
    assert _bare(git_dir) == "true"
