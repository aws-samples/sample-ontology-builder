"""What the compiled SQL of the real questions weighs (docs/local/golden/live.json, not
committed: it names a customer's tables; skipped without it): the tables each reads and
the EXISTS checks the row rules add, against the release deployed before 1.1 (e945403).

Release 1.1 applies every ancestor's rule (COMPILER-DESIGN.md 2.3), which reads more by
definition: one check per reference to an entity whose rule passes down, its tables read
together. It must not read the same rule twice along one path (8537c6e did: 37 table
reads and 29 EXISTS in one question, the same exclusion ten times).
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
# Measured on 1.1: reads mean 1.86, most 20; EXISTS most 6. Every distinct reference to
# an entity is a check of its own (a buyer and a seller): the heaviest question counts
# two tables of a character's goods, each referring to its user by guid and to its
# character by client_ref, and each user to its top character. 1.5x the mean, 2x the most and
# twice the checks leave room for one more reference and fail 8537c6e (2.54, 37, 29).
READS_MEAN_ALLOWED = 1.5
READS_MAX_ALLOWED = 2.0
EXISTS_MAX_ALLOWED = 2 * BEFORE_EXISTS_MAX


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
    assert mean <= READS_MEAN_ALLOWED * BEFORE_READS_MEAN
    assert max(reads) <= READS_MAX_ALLOWED * BEFORE_READS_MAX
    assert max(e for _, _, e, _ in weights) <= EXISTS_MAX_ALLOWED
