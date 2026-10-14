"""Which forms of the Ontop mapping a release reads (core/knowledge/ontop_rows.py
MAPPING_FORMAT), read from its source without importing it: a release rolled back to
answers through Ontop only an active version of a form it reads."""

import ast
from pathlib import Path

ROWS = Path("packages/core/knowledge/ontop_rows.py")
# Where a release from before core was its own folder keeps it.
OLD_ROWS = Path("packages/core/src/knoria_core/knowledge/ontop_rows.py")


def _constant(tree: Path, name: str) -> object | None:
    source = tree / ROWS if (tree / ROWS).exists() else tree / OLD_ROWS
    if not source.exists():
        return None
    for node in ast.parse(source.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            value: object = ast.literal_eval(node.value)
            return value
    return None


def readable(tree: Path) -> tuple[int, ...]:
    """The forms the release in `tree` reads: before forms were said, the first alone."""
    found = _constant(tree, "READS_MAPPING_FORMATS")
    return tuple(found) if isinstance(found, tuple) else (1,)


def written(tree: Path) -> int:
    """The form the release in `tree` publishes."""
    versions = _constant(tree, "WRITES_MAPPING_FORMATS")
    if isinstance(versions, tuple) and versions:
        return int(max(versions))
    found = _constant(tree, "MAPPING_FORMAT")
    return found if isinstance(found, int) else 1
