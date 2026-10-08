"""A warehouse's own documentation of its columns (kept under docs/local/reference, never
committed) is an answer key the knowledge is scored against
(scripts/knowledge_vs_reference.py). If the analyzer could see it, the score would mean
nothing. So nothing the analyzer runs (its packages' sources, prompts included) names any
path under docs/local, and no file but the scorer names the reference. Paths spelled in
parts (Path("docs") / "local" / ...) count."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[3]
# What runs when the analyzer analyzes, answers or edits: every file of these sources.
# core and application are their folders, their tests/ beside their sources: not what runs.
TESTS = [ROOT / "packages" / name / "tests" for name in ("core", "application", "adapters")]
RUNTIME = [
    ROOT / "packages" / "core",
    ROOT / "packages" / "application",
    ROOT / "packages" / "adapters",
    *(ROOT / "packages" / "apps" / p / "src" for p in ("api", "steward", "mcp", "ocr")),
]
SCORER = ROOT / "scripts" / "knowledge_vs_reference.py"
# docs/local and docs/local/reference, however a path is put together.
LOCAL = re.compile(r"docs\W{1,8}local", re.IGNORECASE)
REFERENCE = re.compile(r"docs\W{1,8}local\W{1,8}reference", re.IGNORECASE)


def _files(*where: Path) -> list[Path]:
    """The repository's files under `where`, tracked or not yet (ignored ones aside)."""
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", *where],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout.split()  # fmt: skip
    return [ROOT / f for f in listed if (ROOT / f).is_file()]


def _naming(pattern: re.Pattern[str], files: list[Path]) -> list[str]:
    said = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # an image, a font: names no path
        if pattern.search(text):
            said.append(str(path.relative_to(ROOT)))
    return said


def test_nothing_the_analyzer_runs_names_a_path_under_docs_local():
    files = [f for f in _files(*RUNTIME) if not any(t in f.parents for t in TESTS)]
    assert len(files) > 100  # the sources were read, not an empty list
    assert _naming(LOCAL, files) == []


def test_no_file_but_the_scorer_names_the_reference():
    allowed = {SCORER, Path(__file__)}
    assert _naming(REFERENCE, [f for f in _files(ROOT) if f not in allowed]) == []
