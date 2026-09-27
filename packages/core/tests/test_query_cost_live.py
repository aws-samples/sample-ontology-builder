"""What the compiled SQL of the real questions weighs (docs/local/golden/live.json, not
committed: it names a customer's tables; skipped without it): the tables each reads and
the EXISTS checks the row rules add, against the release deployed before 1.1 (e945403).

Release 1.1 applies every ancestor's rule (COMPILER-DESIGN.md 2.3), which reads more by
definition: one check per ancestor entity that marks rows, its tables read once. It must
not read the same rule again along another path (8537c6e did: 37 table reads and 29
EXISTS in one question, the same exclusion ten times).
"""

import json
import sys
from pathlib import Path

import pytest
import sqlglot
from sqlglot import exp

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from aliases import repeated_checks

LIVE = Path(__file__).parents[3] / "docs/local/golden/live.json"

# e945403 over the same 81 compiled questions (/tmp/c2_cost.py, 2026-09-27): table reads
# per query, mean and most; EXISTS per query, most.
BEFORE_READS_MEAN = 1.28
BEFORE_READS_MAX = 11
BEFORE_EXISTS_MAX = 3
# Measured on 1.1: reads mean 1.70, most 14 (+3 at most per question: the user entity of a
# character's row); EXISTS most 2. 1.4 leaves room for one more ancestor entity in a
# question and fails 8537c6e's 2.0x mean and 3.4x most.
ALLOWED = 1.4


def _weights() -> list[tuple[str, int, int, str]]:
    live = json.loads(LIVE.read_text(encoding="utf-8"))
    found = []
    for key, case in live["cases"].items():
        raw = live["snapshots"][key.split(":")[0]]
        if "customer_01" not in json.dumps(raw)[:20000]:
            continue
        snapshot = KnowledgeSnapshot.model_validate(raw)
        try:
            sql = compile_spec(snapshot, QuerySpec.model_validate(case["spec"])).sql
        except CompileError:
            continue
        tree = sqlglot.parse_one(sql, read="trino")
        reads = sum(1 for t in tree.find_all(exp.Table) if t.db)
        found.append((key, reads, sum(1 for _ in tree.find_all(exp.Exists)), sql))
    return found


@pytest.mark.skipif(not LIVE.exists(), reason="the live corpus is local only")
def test_the_real_questions_read_each_rule_once_and_not_much_more_than_before():
    weights = _weights()
    assert weights
    repeated = [key for key, _, _, sql in weights if repeated_checks(sql)]
    assert not repeated, f"a check made twice: {repeated}"
    reads = [r for _, r, _, _ in weights]
    mean = sum(reads) / len(reads)
    print(f"\n{len(weights)} questions: reads mean {mean:.2f}, most {max(reads)}")
    assert mean <= ALLOWED * BEFORE_READS_MEAN
    assert max(reads) <= ALLOWED * BEFORE_READS_MAX
    assert max(e for _, _, e, _ in weights) <= BEFORE_EXISTS_MAX
