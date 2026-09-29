"""The checks a commit runs before it is made: ruff on the staged Python files, and the
test modules of what they change (a test module itself, or every test module importing
a changed source module). While no one watches, this is the net under each commit.
A staged change to the core package that alters what an answer path sends the model (its
request on the prompt A/B's fixture, built with no model call) is warned about unless a
prompt A/B report measured that request; the warning never fails the commit.

    uv run python scripts/precommit.py      (the git hook: mise run hooks)
"""

import json
import re
import subprocess
import sys
from pathlib import Path

from prompt_ab import CORE, REPORTS, staged_changes

ROOT = Path(__file__).resolve().parents[1]


def staged() -> list[str]:
    out = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [p for p in out.splitlines() if p.endswith(".py")]


def module_of(path: str) -> str | None:
    """packages/core/src/knoria_core/analysis/link.py -> knoria_core.analysis.link"""
    found = re.match(r"packages/[^/]+/src/(.+)\.py$", path)
    if not found:
        return None
    return found.group(1).replace("/", ".").removesuffix(".__init__")


def tests_for(paths: list[str], root: Path = ROOT) -> list[str]:
    """The test modules to run: those staged, and those importing a staged module."""
    chosen = {p for p in paths if re.search(r"/tests/(.*/)?test_[^/]+\.py$", p)}
    modules = [m for m in (module_of(p) for p in paths) if m]
    if modules:
        wanted = re.compile(
            r"^\s*(from|import)\s+(" + "|".join(re.escape(m) for m in modules) + r")\b", re.M
        )
        for test in sorted(root.glob("packages/*/tests/**/test_*.py")):
            if wanted.search(test.read_text(encoding="utf-8")):
                chosen.add(str(test.relative_to(root)))
    return sorted(chosen)


def heads(root: Path = ROOT) -> set[str]:
    """HEAD and its parent: a report over either is over the change being committed."""
    found = set()
    for ref in ("HEAD", "HEAD^"):
        out = subprocess.run(
            ["git", "rev-parse", "--verify", "-q", ref], cwd=root, capture_output=True, text=True
        )
        if out.returncode == 0:
            found.add(out.stdout.strip())
    return found


def warning_for(changed: dict[str, str], reports: Path, commits: set[str]) -> str:
    """A warning naming the changed paths (path -> its requests' digest) no prompt A/B
    report of `commits` measured those requests of; '' when there are none."""
    measured: set[tuple[str, str]] = set()
    for report in sorted(reports.glob("*.json")) if reports.is_dir() else []:
        try:
            read = json.loads(report.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if isinstance(read, dict) and read.get("head") in commits:
            measured.update((read.get("digests") or {}).items())
    missing = [p for p, d in changed.items() if (p, d) not in measured]
    if not missing:
        return ""
    return (
        f"WARNING: prompt changed ({', '.join(missing)}): run `mise run prompt-ab` before merging"
    )


def prompt_warning(paths: list[str], reports: Path, commits: set[str], root: Path = ROOT) -> str:
    """When the staged change touches the core package, which answer paths' requests it
    alters (no model is called), warned about unless a report measured them."""
    if not any(p.startswith(f"{CORE}/") for p in paths):
        return ""
    return warning_for(staged_changes(root), reports, commits)


def main() -> int:
    # Said every time: a hook a hooks path stopped reaching would be silent otherwise.
    print("precommit ran", flush=True)
    paths = staged()
    if not paths:
        return 0
    warning = prompt_warning(paths, REPORTS, heads())
    if warning:
        print(warning)
    for command in (["ruff", "check", *paths], ["ruff", "format", "--check", *paths]):
        if subprocess.run(["uv", "run", *command], cwd=ROOT).returncode:
            return 1
    tests = tests_for(paths)
    if not tests:
        return 0
    print(f"precommit: {len(tests)} test module(s) of the staged change")
    return subprocess.run(["uv", "run", "pytest", "-q", "-x", *tests], cwd=ROOT).returncode


if __name__ == "__main__":
    sys.exit(main())
