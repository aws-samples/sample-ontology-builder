"""Check CDK deployment approval against security changes since the deployed-app tag."""

import os
import subprocess
import sys

LEDGER = "docs/operations/security-changes.md"
LEGACY_LEDGER = "docs/SECURITY-CHANGES.md"
# Last version of the original ledger, before changing its language and location.
LEGACY_END = "e06b6e1270e20ad33d3ec12bd86aef9137d14f86"
LEGACY_MARKER = "보안 diff"
MARKER = "- Security diff: "
APPROVALS = ("broadening", "never")


def added_rows(diff: str) -> list[str]:
    """Added English ledger entries with a description after the marker."""
    return [
        line
        for line in diff.splitlines()
        if line.startswith("+" + MARKER) and line.removeprefix("+" + MARKER).strip()
    ]


def approval(asked: str, diff: str) -> tuple[str, str]:
    """Return the selected CDK mode, or the reason for refusing the request."""
    asked = asked or "broadening"
    if asked not in APPROVALS:
        return "", f"KNORIA_APPROVAL={asked}: one of {', '.join(APPROVALS)}"
    if asked == "never" and not added_rows(diff):
        return (
            "",
            f"KNORIA_APPROVAL=never requires a new security change in {LEDGER} since deployment",
        )
    return asked, ""


def ledger_at(ref: str, path: str) -> str | None:
    exists = subprocess.check_output(["git", "ls-tree", "--name-only", ref, "--", path], text=True)
    if not exists.strip():
        return None
    return subprocess.check_output(["git", "show", f"{ref}:{path}"], text=True)


def recorded_changes() -> str:
    """Compare actual entries across the path migration without treating a rename as approval."""
    deployed = ledger_at("deployed-app", LEDGER)
    current = ledger_at("HEAD", LEDGER)
    if current is None:
        return ""
    seen = set((deployed or "").splitlines())
    changes = ["+" + row for row in current.splitlines() if row not in seen]
    # A genuine new English entry also works in a shallow clone containing both
    # deployment refs. Only legacy approval needs the original ledger history.
    if deployed is None and not added_rows("\n".join(changes)):
        legacy = ledger_at("deployed-app", LEGACY_LEDGER)
        if legacy is not None:
            ancestor = subprocess.run(
                ["git", "merge-base", "--is-ancestor", "deployed-app", LEGACY_END], check=False
            )
            if ancestor.returncode not in (0, 1):
                raise RuntimeError("Cannot verify the original security ledger history")
            if ancestor.returncode == 0:
                original = ledger_at(LEGACY_END, LEGACY_LEDGER)
                if original is None:
                    raise RuntimeError("Missing original security ledger")
                legacy_seen = set(legacy.splitlines())
                changes.extend(
                    "+" + MARKER + row
                    for row in original.splitlines()
                    if LEGACY_MARKER in row and row not in legacy_seen
                )
    return "\n".join(changes)


def main() -> int:
    asked = os.environ.get("KNORIA_APPROVAL", "")
    diff = recorded_changes() if asked == "never" else ""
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
