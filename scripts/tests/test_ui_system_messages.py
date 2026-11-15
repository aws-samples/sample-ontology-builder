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


def _messages(tree: ast.AST) -> list[tuple[int, str]]:
    """Direct templates and unambiguous static names, respecting local shadowing."""
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    scopes = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)

    def scope(node: ast.AST) -> ast.AST | None:
        owner = parents.get(node)
        while owner is not None and not isinstance(owner, scopes):
            owner = parents.get(owner)
        return owner

    bindings: dict[ast.AST | None, dict[str, set[str | None]]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            parent = parents[node]
            value = (
                _template(parent.value)
                if isinstance(parent, ast.Assign | ast.AnnAssign) and parent.value is not None
                else None
            )
            bindings.setdefault(scope(node), {}).setdefault(node.id, set()).add(value)
        elif isinstance(node, ast.arg):
            bindings.setdefault(scope(node), {})[node.arg] = {None}

    def resolve(node: ast.AST) -> str | None:
        if not isinstance(node, ast.Name):
            return _template(node)
        owner = scope(node)
        while owner is not None:
            values = bindings.get(owner, {}).get(node.id)
            if values is not None:
                return next(iter(values)) if len(values) == 1 else None
            owner = scope(owner)
        return None

    messages = []
    for node in ast.walk(tree):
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
        for value in [*node.args, *(keyword.value for keyword in node.keywords)]:
            text = resolve(value)
            if text and HANGUL.search(text):
                messages.append((node.lineno, text))
    return messages


def test_named_messages_respect_scope_and_skip_dynamic_or_reassigned_values():
    tree = ast.parse(
        """
MESSAGE = "공통 오류"
def first():
    message = "첫 오류"
    raise HTTPException(503, message)
def second(message):
    raise ValueError(message)
def third():
    raise Refused(MESSAGE)
def fourth():
    message = unknown()
    raise ValueError(message)
def fifth(condition):
    message = "처음"
    if condition:
        message = "다음"
    raise Refused(message)
def sixth():
    raise HTTPException(status_code=403, detail=MESSAGE)
"""
    )
    assert [text for _, text in _messages(tree)] == ["첫 오류", "공통 오류", "공통 오류"]


def test_static_service_refusals_and_their_templates_have_ui_translations():
    # Locale keys are complete string literals even when Prettier moves their values.
    keys = _keys(CATALOG)
    files = subprocess.check_output(
        ["git", "ls-files", "packages"], cwd=ROOT, text=True
    ).splitlines()
    missing: list[str] = []
    for name in files:
        if not name.endswith(".py") or "/tests/" in name or not (ROOT / name).is_file():
            continue
        for line, text in _messages(ast.parse((ROOT / name).read_text())):
            if text not in keys:
                missing.append(f"{name}:{line}: {text}")
    assert not missing, "\n".join(missing)


def test_every_query_refusal_code_has_a_ui_message():
    from core.query.refusals import KO

    assert _keys(CATALOG.with_name("refusals.ts")) == set(KO)
