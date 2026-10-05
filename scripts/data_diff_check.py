"""Refuse a data stack deploy that would change what is there, beyond the data lake's
lifecycle rules.

The data stack holds what cannot be rebuilt: the table, the artifact, data lake and
document buckets. This runs the full `cdk diff Knoria-Data --exclusively` (a read-only
change set, for accurate replacement information), prints it, and fails when it removes
a resource, replaces or may replace one, or changes an existing one in any way but the
data lake bucket's LifecycleConfiguration. A new resource is no change to what is there:
added resources pass, with what comes with them (their outputs, the IAM statements of a
new resource's policy), each of them an addition (d5, 2026-10-06: the copies bucket).

    uv run python scripts/data_diff_check.py
    (KNORIA_ALLOW_DATA_CHANGE=1 to deploy another change on purpose)
"""

import os
import re
import subprocess
import sys
from pathlib import Path

STACK = "Knoria-Data"
ALLOW = "KNORIA_ALLOW_DATA_CHANGE"
INFRA = Path(__file__).resolve().parent.parent / "packages" / "infra"

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
# `[~] AWS::S3::Bucket Datalake Datalake290A29DB`: a change to a resource.
_RESOURCE = re.compile(r"^\[(?P<op>[^\]]+)\] (?P<type>\S+) (?P<path>\S+) (?P<id>\S+)")
# ` └─ [~] LifecycleConfiguration`: a property of the resource above.
_PROPERTY = re.compile(r"^ [├└]─ \[[^\]]+\] (?P<name>\S+)")
_SECTIONS = {
    "IAM Statement Changes",
    "IAM Policy Changes",
    "Security Group Changes",
    "Parameters",
    "Outputs",
    "Conditions",
    "Mappings",
    "Metadata",
    "Other Changes",
}
# The sections an addition comes with (a new resource's policy statements, its outputs):
# each of their entries must be an addition.
_TABLES = {"IAM Statement Changes", "IAM Policy Changes"}
_ADDED = {"Resources", "Outputs", *_TABLES}


def problems(diff: str) -> list[str]:
    """What in the diff is neither an addition nor a change to the data lake bucket's
    lifecycle rules."""
    lines = [_ANSI.sub("", line).rstrip() for line in diff.splitlines()]
    found: list[str] = []
    if not any(line.startswith(f"Stack {STACK}") for line in lines):
        return [f"no diff of {STACK} in the output"]
    if any(
        re.search(r"requires replacement|may be replaced|may cause replacement", line, re.I)
        or (line.startswith("[") and line.endswith(" replace"))
        for line in lines
    ):
        found.append("a resource is or may be replaced")
    # Every resource the diff adds, by its construct path: a resource added under one of
    # them (a new bucket's policy) comes with it; one added under an existing resource
    # (a new policy of the artifacts bucket) changes what is there.
    added = {
        m["path"] for line in lines if (m := _RESOURCE.match(line)) is not None and m["op"] == "+"
    }
    section = ""
    resource: re.Match[str] | None = None
    for line in lines:
        if line in _SECTIONS or line == "Resources":
            section = line
            if section not in _ADDED:
                found.append(f"a change outside the resources: {line}")
            continue
        if section in _TABLES:
            # A row of the table: "│ + │ …" added, "│ - │ …" removed; the rest frame it.
            mark = line[1:4].strip() if line.startswith("│") else ""
            if mark and mark != "+":
                found.append(f"a statement removed or changed in {section}")
            continue
        if section == "Outputs" and line.startswith("["):
            if not line.startswith("[+]"):
                found.append(f"an existing output changed: {line[:80]}")
            continue
        if line.startswith("["):
            resource = _RESOURCE.match(line)
            if resource is None:
                found.append(f"a change that is not to a resource: {line}")
                continue
            op, kind, path = resource["op"], resource["type"], resource["path"]
            if "-" in op:
                found.append(f"a resource is removed: {kind} {path}")
            elif op == "+" and (path.split("/")[0] in added or "/" not in path):
                resource = None  # a new resource, or one of a new one: nothing there changes
            elif op == "+":
                found.append(f"a resource added to an existing one: {kind} {path}")
                resource = None
            elif op != "~" or kind != "AWS::S3::Bucket" or path != "Datalake":
                found.append(f"a change outside the data lake bucket: [{op}] {kind} {path}")
                resource = None
            continue
        prop = _PROPERTY.match(line)
        if prop and resource is not None and prop["name"] != "LifecycleConfiguration":
            found.append(f"a change to the data lake bucket's {prop['name']}")
    return found


def main() -> int:
    ran = subprocess.run(
        ["pnpm", "exec", "cdk", "diff", STACK, "--exclusively"],
        cwd=INFRA,
        capture_output=True,
        text=True,
        check=False,
    )
    diff = ran.stdout + ran.stderr
    print(diff)
    if ran.returncode != 0:
        print(f"data-diff-check: cdk diff failed ({ran.returncode})")
        return 1
    found = problems(diff)
    for problem in found:
        print(f"data-diff-check: {problem}")
    if found and os.environ.get(ALLOW) != "1":
        print(f"data-diff-check: refused; {ALLOW}=1 deploys it on purpose")
        return 1
    print(
        "data-diff-check: "
        + ("allowed by " + ALLOW if found else "additions and lifecycle rules only")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
