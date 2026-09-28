"""The checks a commit runs before it is made: ruff on the staged Python files, and the
test modules of what they change (a test module itself, or every test module importing
a changed source module). While no one watches, this is the net under each commit.
A staged change to an answer path's prompt module with no prompt A/B report over it is
warned about (the A/B asks the model; the hook stays offline and fast).

    uv run python scripts/precommit.py      (the git hook: mise run hooks)
"""

import json
import re
import subprocess
import sys
from pathlib import Path

from prompt_ab import PROMPT_FILES, REPORTS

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


def heads() -> set[str]:
    """HEAD and its parent: a report over either is over the change being committed."""
    found = set()
    for ref in ("HEAD", "HEAD^"):
        out = subprocess.run(
            ["git", "rev-parse", "--verify", "-q", ref], cwd=ROOT, capture_output=True, text=True
        )
        if out.returncode == 0:
            found.add(out.stdout.strip())
    return found


def staged_blobs(paths: list[str]) -> dict[str, str]:
    """The staged content (its git blob) of each staged prompt module."""
    found = {}
    for path in paths:
        if path in PROMPT_FILES:
            found[path] = subprocess.run(
                ["git", "rev-parse", f":{path}"], cwd=ROOT, capture_output=True, text=True
            ).stdout.strip()
    return found


def prompt_warning(
    paths: list[str], reports: Path, commits: set[str], blobs: dict[str, str] | None = None
) -> str:
    """A warning when a staged path is a prompt module of an answer path that no prompt
    A/B report of `commits` compared (on the staged content, `blobs`, when given); ''
    otherwise."""
    staged_prompts = [p for p in paths if p in PROMPT_FILES]
    if not staged_prompts:
        return ""
    found = []
    for report in sorted(reports.glob("*.json")) if reports.is_dir() else []:
        try:
            read = json.loads(report.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if isinstance(read, dict) and read.get("head") in commits:
            found.append(read)

    def measured(file: str) -> bool:
        return any(
            PROMPT_FILES[file] in r.get("compared", [])
            and (blobs is None or r.get("files", {}).get(file) == blobs.get(file))
            for r in found
        )

    missing = sorted({PROMPT_FILES[f] for f in staged_prompts if not measured(f)})
    if not missing:
        return ""
    return (
        f"WARNING: prompt changed ({', '.join(missing)}): run `mise run prompt-ab` before merging"
    )


def main() -> int:
    # Said every time: a hook a hooks path stopped reaching would be silent otherwise.
    print("precommit ran", flush=True)
    paths = staged()
    if not paths:
        return 0
    warning = prompt_warning(paths, REPORTS, heads(), staged_blobs(paths))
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
