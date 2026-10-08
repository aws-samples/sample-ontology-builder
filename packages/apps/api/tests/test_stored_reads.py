"""Every read of stored data that reaches knowledge is validated as stored knowledge.

A `Persisted` model (stored knowledge) keeps a field a newer release wrote only when it is
validated with context=STORED; without it the read fails after a rollback. The rule is
checked from the source, not from a list someone keeps:

- A read of stored data is any `X.model_validate_json(...)` in the API's modules (a JSON
  string there is what a repository or an artifact store gave back), and any
  `X.model_validate(...)` in a repository module (`*_store.py`).
- `X` is looked up in the module it is called from. It reaches `Persisted` when it is one,
  or when a field of it does, through models, lists, dicts, unions, optionals and
  `Annotated` (a discriminated union of changes, say), however deep.
- Such a read must pass `context=STORED`. A call on anything but a name (`type(x)`, an
  index) cannot be looked up and fails the test: write it on the model's name.
"""

import ast
import importlib
import sys
import typing
from pathlib import Path

from pydantic import BaseModel

from core.knowledge.model import Persisted

sys.path.insert(0, str(Path(__file__).parent))
from code_paths import module as module_of
from code_paths import sources


def reaches_persisted(t: object, seen: set[type] | None = None) -> bool:
    seen = set() if seen is None else seen
    if isinstance(t, typing.TypeAliasType):
        return reaches_persisted(t.__value__, seen)
    if isinstance(t, type) and issubclass(t, BaseModel):
        if issubclass(t, Persisted):
            return True
        if t in seen:
            return False
        seen.add(t)
        return any(reaches_persisted(f.annotation, seen) for f in t.model_fields.values())
    return any(reaches_persisted(a, seen) for a in typing.get_args(t))


def stored_reads() -> list[tuple[str, int, ast.Call]]:
    """(module, line, call) of every read of stored data in the API's source."""
    found = []
    for path, where in sources():
        module = module_of(where)
        methods = {"model_validate_json"}
        if path.name.endswith("_store.py"):
            methods.add("model_validate")
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in methods
            ):
                found.append((module, node.lineno, node))
    return found


def test_the_scan_finds_the_repositories_reads():
    modules = {m for m, _, _ in stored_reads()}
    assert {"application.knowledge.chat_store", "application.questions.question_store"} <= modules


def test_every_stored_read_that_reaches_knowledge_is_validated_as_stored():
    unmarked = []
    for module, line, call in stored_reads():
        where = f"{module}:{line}"
        receiver = call.func.value
        assert isinstance(receiver, ast.Name), f"{where}: call it on the model's name"
        model = getattr(importlib.import_module(module), receiver.id)
        if not reaches_persisted(model):
            continue
        context = next((k.value for k in call.keywords if k.arg == "context"), None)
        if not (isinstance(context, ast.Name) and context.id == "STORED"):
            unmarked.append(f"{where} {receiver.id}")
    assert not unmarked, f"read without context=STORED: {unmarked}"


def test_reachability_goes_through_lists_unions_and_nested_models():
    from application.knowledge.chat_store import KnowledgeChat
    from application.questions.question_store import Conversation

    assert reaches_persisted(KnowledgeChat)
    assert reaches_persisted(list[KnowledgeChat] | None)
    assert not reaches_persisted(Conversation)
