"""A read after a write sees the write: every read of the table's own items is strongly
consistent (ConsistentRead), so a status the API has just written is what it answers and
what the screen's next poll reads. After a re-analysis ("다시 분석"), the document's POST
answered the analyzed record it had just replaced, and the screen stopped polling.

Only a secondary index cannot be read so (DynamoDB refuses it); its readers are named
here. Fake tables cannot show eventual consistency, so the reads' arguments are checked:
in the code, and on the calls a repository makes."""

import ast
import sys
from pathlib import Path
from typing import Any

from adapters.persistence.document_store import DynamoDocumentRepository
from adapters.persistence.source_store import DynamoSourceRepository

sys.path.insert(0, str(Path(__file__).parent))
from code_paths import sources

READS = {"get_item", "query", "batch_get_item", "scan", "transact_get_items"}
# Strongly consistent by DynamoDB's own rule, with no argument to say so.
CONSISTENT_ALWAYS = {"transact_get_items"}
# The readers of GSI1, eventually consistent by DynamoDB's own rule: a change set waiting
# for review, the projects of a member and a conversation's agent turns are listed a
# moment late at worst (the screen holds the turn it accepted from its receipt and its
# stream; a turn not listed yet is stopped through its question, which the turn reads).
INDEXED = {
    # Background identity reconciliation enumerates GSIs, then strongly reads each owner.
    ("adapters/mcp_oauth_accounts.py", "page"),
    ("adapters/persistence/agent_store.py", "list"),
    ("adapters/persistence/change_store.py", "_pending"),
    ("adapters/persistence/repository.py", "list_for"),
}


def _dicts(function: ast.AST) -> dict[str, ast.Dict]:
    """The dict literals a function names: what `**query` and `RequestItems=` carry."""
    found = {}
    for node in ast.walk(function):
        target = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.value, ast.Dict):
            target, value = node.target, node.value
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
            target, value = node.targets[0], node.value
        if isinstance(target, ast.Name):
            found[target.id] = value
    return found


def _keys(d: ast.Dict) -> set[str]:
    keys = {k.value for k in d.keys if isinstance(k, ast.Constant)}
    for v in d.values:  # RequestItems: {table: {"Keys": ..., "ConsistentRead": True}}
        if isinstance(v, ast.Dict):
            keys |= _keys(v)
    return keys


def _reads() -> list[tuple[str, str, int, set[str]]]:
    """Every read of a DynamoDB table in the API (a store's, a sweep's scan): file,
    function, line, what it passes."""
    reads = []
    for path, rel in sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            named = _dicts(function)
            for call in ast.walk(function):
                if not (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr in READS
                ):
                    continue
                receiver = ast.unparse(call.func.value)
                if not any(t in receiver for t in ("table", "_resource", "_dynamo")):
                    continue  # not DynamoDB (a warehouse's query)
                passed = {k.arg for k in call.keywords if k.arg}
                if call.func.attr in CONSISTENT_ALWAYS:
                    passed.add("ConsistentRead")
                for k in call.keywords:
                    value = k.value
                    if isinstance(value, ast.Name) and value.id in named:
                        passed |= _keys(named[value.id])
                    elif isinstance(value, ast.Dict):
                        passed |= _keys(value)
                reads.append((rel, function.name, call.lineno, passed))
    return reads


def test_every_read_of_the_table_s_own_items_is_consistent():
    reads = _reads()
    assert len(reads) > 30  # the scan found the stores' reads
    loose = [
        f"{f}:{line} {fn}"
        for f, fn, line, passed in reads
        if "ConsistentRead" not in passed and "IndexName" not in passed
    ]
    assert loose == [], "reads that may not see a write just made: " + ", ".join(loose)


def test_only_the_named_readers_of_an_index_read_it_and_none_asks_it_to_be_consistent():
    indexed = {(f, fn) for f, fn, _, passed in _reads() if "IndexName" in passed}
    assert indexed == INDEXED
    both = [(f, fn) for f, fn, _, passed in _reads() if {"IndexName", "ConsistentRead"} <= passed]
    assert both == []  # DynamoDB refuses a consistent read of a secondary index


class _Recording:
    """A table that answers nothing and keeps what it was asked."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def get_item(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("get_item", kwargs))
        return {}

    def query(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("query", kwargs))
        return {"Items": []}


def _repository(kind: type) -> tuple[Any, _Recording]:
    repository = object.__new__(kind)
    table = _Recording()
    repository._table = table
    return repository, table


def test_a_document_and_a_source_are_read_as_last_written_by_their_get_and_their_list():
    for kind in (DynamoDocumentRepository, DynamoSourceRepository):
        repository, table = _repository(kind)
        assert repository.get("p", "x") is None
        assert repository.list("p") == []
        queries = 2 if kind is DynamoDocumentRepository else 1
        assert [name for name, _ in table.calls] == ["get_item", *(["query"] * queries)]
        assert all(kwargs.get("ConsistentRead") is True for _, kwargs in table.calls), kind
        if kind is DynamoDocumentRepository:
            table.calls.clear()
            assert repository.list("p", standalone=True) == []
            assert [name for name, _ in table.calls] == ["query"]
            assert table.calls[0][1]["ConsistentRead"] is True
