"""A new Korean service refusal must not silently bypass the UI's language selection."""

import ast
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[2]
CATALOG = ROOT / "packages/apps/web/src/i18n/locales/ko/server.ts"
COMMON = CATALOG.with_name("common.ts")
HANGUL = re.compile("[가-힣]")
# Calls whose Korean words reach a person: an API detail or a refusal, and the exceptions
# and results whose words become a stored job, question, turn or evaluation error, a
# path's fall-through reason or an API detail (str(error)); the web says each through
# jobError/serverMessage. Prompt text, logs and CLI output are none of these.
SHOWN = {
    "HTTPException",
    "Refused",
    "coded",
    "ValueError",
    "LookupError",
    "RuntimeError",
    "ContextError",
    "EditError",
    "UnsupportedDocument",
    "EvaluationConflict",
    "JsonFormatError",
    "CsvFormatError",
    "SourceUnreachable",
    "DecisionRefused",
    "RepublishRefused",
    "PublicationStartRefused",
    "NewerKnowledge",
    "StaleCandidate",
    "KnowledgeIntegrityError",
    "ReviewUnavailable",
    "CollectionChanged",
    "ExpansionConflict",
    "McpCallError",
    "TurnLimit",
    "NotGiven",
    "PolicyRefused",
    "IntentError",
    "DirectError",
    "ExpandError",
    "TranslationError",
    "ScanStopped",
    "QueryTruncated",
    "SourceConflict",
    "GoldFailed",
    "ExtractionFailed",
    "ReadingFailed",
    "Overflow",
    "Fallthrough",
    "PathAnswer",
    "SparqlAnswer",
    "OntopRun",
    "ImportResult",
}
# Where an `error` is a tool's result read by a model, not a failure shown to a person.
MODEL_ERRORS = {
    "packages/core/knowledge/steward.py",
    "packages/apps/steward/src/knoria_steward/desk.py",
}
# The web reads the words after a leading "[code] " (jobs.ts jobError).
CODE = re.compile(r"^\[(?:[a-z_]+(?:\.[a-z_]+)+|\{\{value0\}\})\]\s*")


def _keys(path: Path) -> set[str]:
    return {
        ast.literal_eval(match.group(1))
        for match in re.finditer(r"""^\s*((['"]).*?\2):""", path.read_text(), re.MULTILINE)
    }


def _agent_errors() -> set[str]:
    """Agent turn failures the web says from common.ts (jobs.ts AGENT_ERRORS)."""
    block = re.search(r"^  agentError: \{(.*?)^  \},", COMMON.read_text(), re.MULTILINE | re.DOTALL)
    assert block is not None
    return {
        ast.literal_eval(m.group(1))
        for m in re.finditer(r"""^\s*\w+: ('.*'),$""", block.group(1), re.MULTILINE)
    }


def _pattern(template: str) -> re.Pattern[str]:
    """What a template matches on the web (server-messages.ts): its values as any text."""
    parts = re.split(r"(\{\{\w+\}\})", template)
    return re.compile(
        "".join(re.escape(part) if i % 2 == 0 else "[\\s\\S]*?" for i, part in enumerate(parts))
        + "$"
    )


def _refusals() -> list[str]:
    """Query refusals' words with a value in each slot: said by their code (refusals.ts)."""
    from core.query.refusals import KO

    return [re.sub(r"\{\w+\}", "X", text) for text in KO.values()]


def _known(text: str, keys: set[str], refusals: list[str] | None = None) -> bool:
    """A key as written, or its words after a "[code] " the web strips (a "[{value}] "
    code shifts the later parameters' numbers down by one). Words that would also take a
    query refusal's are said by the refusal's code, never by a catalog key."""
    if text in keys or any(_pattern(text).match(words) for words in refusals or []):
        return True
    words = CODE.sub("", text, count=1)
    if words != text and text.startswith("[{{value0}}]"):
        words = re.sub(
            r"\{\{value(\d+)\}\}", lambda m: f"{{{{value{int(m.group(1)) - 1}}}}}", words
        )
    return words in keys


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


def _messages(tree: ast.AST, errors: bool = True) -> list[tuple[int, str]]:
    """Direct templates and unambiguous static names, respecting local shadowing: the
    arguments of SHOWN calls and, with `errors`, what is written as an `error` (a keyword,
    an attribute or item, a dict's key)."""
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

    def error_values(node: ast.AST) -> list[ast.AST]:
        if isinstance(node, ast.keyword):
            return [node.value] if node.arg == "error" else []
        if isinstance(node, ast.Assign):
            return [
                node.value
                for target in node.targets
                if (isinstance(target, ast.Attribute) and target.attr == "error")
                or (
                    isinstance(target, ast.Subscript)
                    and isinstance(target.slice, ast.Constant)
                    and target.slice.value == "error"
                )
            ]
        if isinstance(node, ast.Dict):
            return [
                value
                for key, value in zip(node.keys, node.values, strict=True)
                if isinstance(key, ast.Constant) and key.value == "error"
            ]
        return []

    messages = []
    for node in ast.walk(tree):
        values = error_values(node) if errors else []
        if isinstance(node, ast.Call):
            function = node.func
            called = (
                function.id
                if isinstance(function, ast.Name)
                else function.attr
                if isinstance(function, ast.Attribute)
                else ""
            )
            # An exception class's own words: super().__init__(message).
            raised = (
                called == "__init__"
                and isinstance(function, ast.Attribute)
                and isinstance(function.value, ast.Call)
                and isinstance(function.value.func, ast.Name)
                and function.value.func.id == "super"
            )
            if called in SHOWN or raised:
                values = [*node.args, *(keyword.value for keyword in node.keywords)]
        for value in values:
            text = resolve(value)
            if text and HANGUL.search(text):
                messages.append((getattr(value, "lineno", 0), text))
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


def test_shown_exceptions_and_stored_errors_are_read_but_not_other_calls():
    tree = ast.parse(
        """
class Missing(Exception):
    def __init__(self, name):
        super().__init__(f"{name}이(가) 없습니다.")
def first(job, row):
    raise ContextError("설명 자료를 읽지 못했습니다.")
def second(job, row):
    job.error = "작업이 멈췄습니다."
    row["error"] = f"{row} 행을 읽지 못했습니다."
    return Result(status="failed", error="저장하지 못했습니다.")
def third():
    log.warning("기록만 남깁니다.")
    return {"error": "되돌렸습니다.", "message": "모델이 읽는 말"}
"""
    )
    texts = sorted(text for _, text in _messages(tree))
    assert texts == sorted(
        [
            "{{value0}}이(가) 없습니다.",
            "설명 자료를 읽지 못했습니다.",
            "작업이 멈췄습니다.",
            "{{value0}} 행을 읽지 못했습니다.",
            "저장하지 못했습니다.",
            "되돌렸습니다.",
        ]
    )
    assert sorted(text for _, text in _messages(tree, errors=False)) == [
        "{{value0}}이(가) 없습니다.",
        "설명 자료를 읽지 못했습니다.",
    ]


def test_a_leading_code_is_read_as_the_web_reads_it():
    keys = {"없는 컬럼입니다: {{value0}}", "{{value0}}: 묻지 않았습니다."}
    assert _known("[join.column] 없는 컬럼입니다: {{value0}}", keys)
    assert _known("[{{value0}}] {{value1}}: 묻지 않았습니다.", keys)
    assert not _known("[주의] 없는 컬럼입니다: {{value0}}", keys)
    assert _known("없는 테이블 {{value0}}", set(), ["없는 테이블 X입니다."])


def test_static_service_refusals_and_their_templates_have_ui_translations():
    # Locale keys are complete string literals even when Prettier moves their values.
    keys = _keys(CATALOG) | _agent_errors()
    refusals = _refusals()
    files = subprocess.check_output(
        ["git", "ls-files", "packages"], cwd=ROOT, text=True
    ).splitlines()
    missing: list[str] = []
    for name in files:
        if not name.endswith(".py") or "/tests/" in name or not (ROOT / name).is_file():
            continue
        tree = ast.parse((ROOT / name).read_text())
        for line, text in _messages(tree, errors=name not in MODEL_ERRORS):
            if not _known(text, keys, refusals):
                missing.append(f"{name}:{line}: {text}")
    assert not missing, "\n".join(missing)


def test_no_catalog_template_takes_a_query_refusals_words():
    # A refusal on another path keeps its words unless its own code says them
    # (AnswerCard): a catalog key matching them would say them without the code.
    refusals = _refusals()
    taken = [
        key
        for key in _keys(CATALOG)
        if "{{" in key and any(_pattern(key).match(words) for words in refusals)
    ]
    assert not taken, "\n".join(taken)


def test_every_query_refusal_code_has_a_ui_message():
    # The screen's refusal words are core's catalogue (core/query/refusal_texts), which the
    # locale modules import; every code in each language: test_person_refusals.
    from core.query.refusals import KO, SAID

    assert all(set(said) == set(KO) for said in SAID.values())


def test_words_said_in_the_reader_s_language_are_the_web_s_keys_in_korean():
    # Said by the reader's language where they are made (core/query/context.SAID, the
    # retry and skip reasons of asked_words), not by a SHOWN call this scan reads: their
    # Korean words, after the code, stay the keys the web translates them by.
    from core.query import asked_words, context

    keys = _keys(CATALOG)

    def keyed(text: str) -> str:
        numbers = iter(range(len(text)))
        return re.sub(r"\{\w+(?::[^}]*)?\}", lambda _: f"{{{{value{next(numbers)}}}}}", text)

    for code, texts in context.SAID.items():
        assert _known(f"[{code}] " + keyed(texts["ko"]), keys), code
    for kind in (
        "ontop_skipped",
        "retry_over_budget",
        "retry_same_tables",
        "retry_same_tables_within",
    ):
        assert keyed(asked_words._SAID[kind]["ko"]) in keys, kind


def test_every_reason_a_whole_result_is_not_given_has_a_ui_message():
    # Kept on the question by the run that ends for it (application/questions/full_result.py),
    # chosen among named words by none of the SHOWN calls: each is read by its name here.
    from application.questions import full_result

    said = {
        name: words
        for name, words in vars(full_result).items()
        if isinstance(words, str) and words.startswith("[full_result.")
    }
    assert len(said) == 9
    keys = _keys(CATALOG)
    assert not [name for name, words in said.items() if not _known(words, keys)]
