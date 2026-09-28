"""The checks a commit runs before it is made: ruff on the staged Python files, and the
test modules of what they change (a test module itself, or every test module importing
a changed source module). While no one watches, this is the net under each commit.

    uv run python scripts/precommit.py      (the git hook: mise run hooks)
"""

import re
import subprocess
import sys
from pathlib import Path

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


def main() -> int:
    # Said every time: a hook a hooks path stopped reaching would be silent otherwise.
    print("precommit ran", flush=True)
    paths = staged()
    if not paths:
        return 0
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
