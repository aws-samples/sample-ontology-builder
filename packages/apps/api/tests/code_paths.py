"""Where this code base's Python sources are, and each file's module: the API's
(packages/apps/api/src/knoria_api) and the libraries that are their folders
(packages/application, packages/adapters; docs/ARCHITECTURE.md). The guards that read the
sources read them all, wherever a module moved."""

from pathlib import Path

ROOT = Path(__file__).parents[4]
FOLDERS = [
    ROOT / "packages/apps/api/src/knoria_api",
    ROOT / "packages/application",
    ROOT / "packages/adapters",
]


def sources() -> list[tuple[Path, str]]:
    """Each source file and its path as imported: knoria_api/app.py,
    application/questions/question_runner.py (a library's tests left out)."""
    found = []
    for folder in FOLDERS:
        for path in sorted(folder.rglob("*.py")):
            if "tests" in path.relative_to(folder).parts:
                continue
            found.append((path, path.relative_to(folder.parent).as_posix()))
    return found


def module(where: str) -> str:
    """knoria_api/workers/graph_loader.py -> knoria_api.workers.graph_loader"""
    return where.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
