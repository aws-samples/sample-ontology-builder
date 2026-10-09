"""Where the local corpus of real questions is (docs/local/golden/live-r6.json, never
committed: it names a customer's tables; r2 since its expects are the plan's,
2026-10-07; r4 since a bucket note names only the figures it buckets, one case: r3 was a
draft never committed; r5 since a holding split day by day says no days were added up,
one case; r6 since a period of no data along time is said once and a refusal of no tie
names the tables that tie, two cases; live.json phase 1's kept for the checkouts
before): this checkout's, else the
main checkout's, found through the git common dir as precommit finds its identifier
list, so a test run in any worktree reads it. Missing, a local run fails with the path
(a gate that passes because it did not run, 2026-10-05: flip-derived's hook skipped its
live goldens in a worktree); CI, where the corpus never is, skips it by the reason
CI_SKIPS names."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[3]
RELATIVE = Path("docs/local/golden/live-r6.json")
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
