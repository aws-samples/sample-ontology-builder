"""Where the local corpus of real questions is (docs/local/golden/live-r9.json, never
committed: it names a customer's tables; an expectation revised is a new revision of the
file, the older ones kept for the checkouts that read them; r7: a time bucket's rows the
buckets of rows unless asked to fill, empty.zero 2026-12-08; r9: the note on the figures
of two tables says which are 0, across.met 2026-12-28): this checkout's, else the main
checkout's, found through the git common dir as precommit finds its identifier
list, so a test run in any worktree reads it. Missing, a local run fails with the path
(a gate that passes because it did not run would hide that a worktree skipped the
corpus); CI, where the corpus never is, skips it by the reason CI_SKIPS names."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[3]
RELATIVE = Path("docs/local/golden/live-r9.json")
LOCAL_ONLY = "the live corpus is local only"


def live_corpus(root: Path = ROOT) -> Path:
    """This checkout's corpus, else the main checkout's (the git common dir's parent)."""
    own = root / RELATIVE
    if own.exists():
        return own
    try:
        common = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
            # The checkout `root` is, not the one a commit hook runs in (GIT_DIR).
            env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
        ).stdout.strip()
    except OSError, subprocess.CalledProcessError:
        return own
    return Path(common).parent / RELATIVE


def require_live(path: Path) -> None:
    """Missing: skipped in CI (named in CI_SKIPS), a failure with the path elsewhere."""
    if path.exists():
        return
    if os.environ.get("CI"):
        pytest.skip(f"{LOCAL_ONLY}: {path}")
    pytest.fail(f"the live corpus is missing: {path} (docs/local of the main checkout)")
