"""A release's knowledge reader floor, without importing its dependencies."""

import ast
from pathlib import Path

MODEL = Path("packages/core/knowledge/model.py")
OLD_MODEL = Path("packages/core/src/knoria_core/knowledge/model.py")


def readable(tree: Path) -> int:
    file = next((tree / path for path in (MODEL, OLD_MODEL) if (tree / path).is_file()), None)
    if file is None:
        return 1
    for statement in ast.parse(file.read_text()).body:
        value: ast.expr | None
        if isinstance(statement, ast.Assign):
            names = [target.id for target in statement.targets if isinstance(target, ast.Name)]
            value = statement.value
        elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
            names, value = [statement.target.id], statement.value
        else:
            continue
        if (
            "SNAPSHOT_SCHEMA" in names
            and isinstance(value, ast.Constant)
            and isinstance(value.value, int)
        ):
            return value.value
    return 1
