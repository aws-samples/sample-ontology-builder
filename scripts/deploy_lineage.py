"""Refuse a deploy whose commit does not contain the release running.

A hotfix deployed off a release tag and not merged into main is undone by the next
deploy from main: release 6 (03e60acc) took 5.1.1's window refusal (fa66d6dd) back out of
the live app on 2026-10-01. So deploy-app asks, before cdk, that the commit stamped on
the running app (KNORIA_COMMIT) be an ancestor of HEAD. A rollback is the one deploy that
goes back on purpose: rollback_to.py says so with KNORIA_ROLLBACK=1. Anything else that
must deploy around it (the first deploy after the history rewrite, whose live stamp names
a commit that is no longer in the repository) names its reason in KNORIA_LINEAGE_OVERRIDE.

    uv run python scripts/deploy_lineage.py      (exit 1: refused, with the reason)
"""

import os
import subprocess
import sys
from collections.abc import Callable

CODE = "deploy.lineage"


def decide(
    live: str,
    head: str,
    *,
    known: Callable[[str], bool],
    contains: Callable[[str, str], bool],
    reachable: Callable[[str], bool] = lambda _commit: True,
    rollback: bool = False,
    override: str = "",
) -> tuple[bool, str]:
    """(allowed, what was decided) for deploying `head` over the release stamped `live`."""
    if rollback:
        return True, f"rollback: {head[:12]} goes in place of {live[:12] or 'an unstamped release'}"
    if override.strip():
        return True, f"override ({override.strip()}): lineage from {live[:12] or '?'} not checked"
    if not live:
        return False, (
            f"[{CODE}] the running app carries no commit stamp, so this deploy cannot show it"
            " keeps what is running; name the reason in KNORIA_LINEAGE_OVERRIDE"
        )
    if not known(live):
        return False, (
            f"[{CODE}] the running release {live[:12]} is not in this repository (a rewritten"
            " history?); name the reason in KNORIA_LINEAGE_OVERRIDE"
        )
    if not reachable(live):
        return False, (
            f"[{CODE}] the running release {live[:12]} is from before a history rewrite (no"
            " branch or tag reaches it); deploy with KNORIA_LINEAGE_OVERRIDE naming why"
        )
    if not contains(live, head):
        return False, (
            f"[{CODE}] {head[:12]} does not contain the running release {live[:12]}: deploying it"
            " would take back what is live (a hotfix off a tag not merged into main?). Merge"
            f" {live[:12]} first"
        )
    return True, f"{head[:12]} contains the running release {live[:12]}"


def _git_ok(*args: str) -> bool:
    return subprocess.run(["git", *args], capture_output=True).returncode == 0


def main() -> int:
    sys.path.insert(0, os.path.dirname(__file__))
    from deployed_commit import deployed_env

    live = deployed_env().get("KNORIA_COMMIT", "")
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    allowed, said = decide(
        live,
        head,
        known=lambda c: _git_ok("cat-file", "-e", f"{c}^{{commit}}"),
        contains=lambda a, b: _git_ok("merge-base", "--is-ancestor", a, b),
        reachable=lambda c: bool(
            subprocess.run(
                ["git", "for-each-ref", "--contains", c, "--count=1", "refs/heads", "refs/tags"],
                capture_output=True,
                text=True,
            ).stdout.strip()
        ),
        rollback=os.environ.get("KNORIA_ROLLBACK") == "1",
        override=os.environ.get("KNORIA_LINEAGE_OVERRIDE", ""),
    )
    print(f"deploy-lineage: {said}", file=sys.stderr if not allowed else sys.stdout)
    return 0 if allowed else 1


if __name__ == "__main__":
    sys.exit(main())
