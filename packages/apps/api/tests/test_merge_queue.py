"""A merge that would make an accepted unit, waiting its turn, conflict is refused before it
lands (scripts/merge_queue.sh): 2026-10-03, a plan unit merged first removed a code another
unit's table still listed, and that unit had to merge main in once more."""

import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parents[4] / "scripts/merge_queue.sh"


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def commit(repo: Path, branch: str, text: str) -> str:
    git(repo, "switch", "-q", "-c", branch, "main")
    (repo / "errors.py").write_text(text)
    git(repo, "commit", "-q", "-am", branch)
    git(repo, "switch", "-q", "main")
    return git(repo, "rev-parse", branch)


def check(repo: Path, candidate: str, queue: str) -> subprocess.CompletedProcess[str]:
    (repo / ".queue").write_text(queue)
    return subprocess.run(
        ["bash", str(SCRIPT), candidate],
        cwd=repo,
        capture_output=True,
        text=True,
        env={**os.environ, "KNORIA_MERGE_QUEUE": str(repo / ".queue")},
    )


def test_a_merge_that_would_make_a_waiting_unit_conflict_is_refused(tmp_path):
    repo = tmp_path
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@t")
    git(repo, "config", "user.name", "t")
    (repo / "errors.py").write_text("a\nb\nc\n")
    (repo / "other.py").write_text("x\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "base")
    waiting = commit(repo, "codes", "a\nb2\nc\n")  # clean on main
    candidate = commit(repo, "drop", "a\nc\n")  # clean on main; removes the line it edits
    git(repo, "switch", "-q", "-c", "elsewhere", "main")
    (repo / "other.py").write_text("y\n")
    git(repo, "commit", "-q", "-am", "elsewhere")
    git(repo, "switch", "-q", "main")
    unrelated = git(repo, "rev-parse", "elsewhere")

    refused = check(repo, candidate, f"# accepted\n{waiting[:8]} codes\n")
    assert refused.returncode == 6 and "codes(" in refused.stdout
    # Another file, or an empty queue, or the waiting unit itself: nothing to refuse.
    assert check(repo, unrelated, f"{waiting[:8]} codes\n").returncode == 0
    assert check(repo, candidate, "").returncode == 0
    assert check(repo, waiting, f"{waiting[:8]} codes\n").returncode == 0
    # A unit that conflicts with main already is its author's to re-merge, not this merge's.
    git(repo, "merge", "-q", "drop", "-m", "drop")
    assert check(repo, unrelated, f"{waiting[:8]} codes\n").returncode == 0
