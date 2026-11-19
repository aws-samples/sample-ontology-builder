"""The approval cdk deploys with: `broadening` (the default) unless the deploy is asked
`never` (KNORIA_APPROVAL=never), which is refused unless docs/SECURITY-CHANGES.md has gained a
security-diff row since the deployed commit (the `deployed-app` tag).

cdk's `broadening` asks on a terminal, and the deploy tasks run with no terminal: an IAM
addition stops them. `never` deploys it without asking, so it is taken only where the
diff was written down for the person approving it (a row naming `보안 diff`). Prints the
approval for the task to pass to cdk; refuses with exit code 1.

    cdk deploy … --require-approval "$(uv run python scripts/deploy_approval.py)"
"""

import os
import subprocess
import sys

MARKER = "보안 diff"
APPROVALS = ("broadening", "never")


def added_rows(diff: str) -> list[str]:
    """The lines a unified diff adds that name a security diff."""
    return [
        line
        for line in diff.splitlines()
        if line.startswith("+") and not line.startswith("+++") and MARKER in line
    ]


def approval(asked: str, diff: str) -> tuple[str, str]:
    """(the approval, "") or ("", why it is refused)."""
    asked = asked or "broadening"
    if asked not in APPROVALS:
        return "", f"KNORIA_APPROVAL={asked}: one of {', '.join(APPROVALS)}"
    if asked == "never" and not added_rows(diff):
        return "", (
            "KNORIA_APPROVAL=never: docs/SECURITY-CHANGES.md has no security-diff row "
            f"('{MARKER}') added since the deployed commit; write the diff down first"
        )
    return asked, ""


def main() -> int:
    asked = os.environ.get("KNORIA_APPROVAL", "")
    diff = ""
    if asked == "never":
        diff = subprocess.run(
            ["git", "diff", "deployed-app..HEAD", "--", "docs/SECURITY-CHANGES.md"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    found, why = approval(asked, diff)
    if why:
        print(f"deploy-approval: {why}", file=sys.stderr)
        return 1
    if found == "never":
        for row in added_rows(diff):
            print(f"deploy-approval: never, for {row[1:120].strip()}", file=sys.stderr)
    print(found)
    return 0


if __name__ == "__main__":
    sys.exit(main())
