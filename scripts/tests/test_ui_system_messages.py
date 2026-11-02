"""A new Korean service refusal must not silently bypass the UI's language selection."""

import ast
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[2]
CATALOG = ROOT / "packages/apps/web/src/i18n/locales/ko/server.ts"
HANGUL = re.compile("[가-힣]")


def _keys(path: Path) -> set[str]:
    return {
        ast.literal_eval(match.group(1))
        for match in re.finditer(r"""^\s*((['"]).*?\2):""", path.read_text(), re.MULTILINE)
    }


def _template(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        index = 0
        for part in node.values:
            if isinstance(part, ast.Constant):
                parts.append(str(part.value))
            else:
                parts.append("{{value" + str(index) + "}}")
                index += 1
        return "".join(parts)
    return None


def test_static_service_refusals_and_their_templates_have_ui_translations():
    # Locale keys are complete string literals even when Prettier moves their values.
    keys = _keys(CATALOG)
    files = subprocess.check_output(
        ["git", "ls-files", "packages"], cwd=ROOT, text=True
    ).splitlines()
    missing: list[str] = []
    for name in files:
        if not name.endswith(".py") or "/tests/" in name:
            continue
        for node in ast.walk(ast.parse((ROOT / name).read_text())):
            if not isinstance(node, ast.Call):
                continue
            function = node.func
            called = (
                function.id
                if isinstance(function, ast.Name)
                else function.attr
                if isinstance(function, ast.Attribute)
                else ""
            )
            if called not in {"HTTPException", "Refused", "coded", "ValueError"}:
                continue
            for value in node.args:
                text = _template(value)
                if text and HANGUL.search(text) and text not in keys:
                    missing.append(f"{name}:{node.lineno}: {text}")
    assert not missing, "\n".join(missing)


def test_every_query_refusal_code_has_a_ui_message():
    from core.query.refusals import KO

    assert _keys(CATALOG.with_name("refusals.ts")) == set(KO)
