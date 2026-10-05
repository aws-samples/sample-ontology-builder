"""What the compiler returns, against the results recorded for each spec (golden/).

The committed corpus holds every spec the tests compile, over the tests' own knowledge.
A local corpus of real questions (docs/local/golden/live.json, not committed: it names
a customer's tables) is read too when it is there. A case matches when the compiler
refuses what it refused, or returns the same rows (in any order), notes, name and code
columns.
"""

import json
import sys
from pathlib import Path

import pytest

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.compiler.result import answer_rows
from knoria_core.query.spec import QuerySpec

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE / "golden"))
from harness import load, run  # noqa: E402
from live_corpus import live_corpus, require_live  # noqa: E402

LIVE = live_corpus()
CORPORA = [HERE / "golden" / "compiler.json", LIVE]


def _cases():
    for path in CORPORA:
        if not path.exists():
            # The live corpus missing: one case says so (failing locally, skipped in CI).
            yield pytest.param(None, "missing", {}, id=f"{path.stem}:missing")
            continue
        corpus = json.loads(path.read_text(encoding="utf-8"))
        for case_id, case in corpus["cases"].items():
            yield pytest.param(corpus, case_id, case, id=f"{path.stem}:{case_id}")


_DBS: dict[tuple[int, str], object] = {}


def _db(corpus, snapshot_key: str, snapshot: KnowledgeSnapshot):
    found = _DBS.get((id(corpus), snapshot_key))
    if found is None:
        found = _DBS[(id(corpus), snapshot_key)] = load(corpus["data"][snapshot_key], snapshot)
    return found


def _sorted(rows):
    return sorted(json.dumps(r, default=str) for r in rows)


@pytest.mark.parametrize("corpus, case_id, case", list(_cases()))
def test_the_compiler_returns_what_it_returned(corpus, case_id, case):
    if corpus is None:
        require_live(LIVE)
    snapshot_key = case_id.split(":")[0]
    snapshot = KnowledgeSnapshot.model_validate(corpus["snapshots"][snapshot_key])
    spec = QuerySpec.model_validate(case["spec"])
    expect = case["expect"]
    if "compile_error" in expect:
        with pytest.raises(CompileError):
            compile_spec(snapshot, spec)
        return
    compiled = compile_spec(snapshot, spec)
    got = run(_db(corpus, snapshot_key, snapshot), compiled.sql)
    assert "error" not in got, got["error"]
    # The answer's own rows: what it says beside them is not recorded.
    own, _ = answer_rows(compiled, got["rows"])
    assert _sorted(own) == _sorted(expect["rows"])
    # Each note says in Korean what the recorded one said.
    assert [n.text for n in compiled.notes] == expect["notes"]
    assert compiled.code_columns == expect["code_columns"]
    assert compiled.name_columns == expect["name_columns"]
    assert compiled.labels == expect["labels"]
    assert compiled.base_table == expect["base_table"]
