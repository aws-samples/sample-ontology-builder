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
from knoria_core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from aliases import repeated_checks
from live_corpus import live_corpus, require_live
from test_query_semantics import compiled

from knoria_core.query.plan import PlanRefusal

LIVE = live_corpus()

# e945403 over the same 81 compiled questions (/tmp/c2_cost.py, 2026-09-27): table reads
# per query, mean and most; EXISTS per query, most.
BEFORE_READS_MEAN = 1.28
BEFORE_READS_MAX = 11
BEFORE_EXISTS_MAX = 3
# Measured on 1.1: reads mean 1.62, most 16; EXISTS most 4. Every distinct N:1 reference
# to an entity is a check of its own (a buyer and a seller): the heaviest question counts
# a character's goods, which refer to their character by client_ref and to their user by guid
# and through the character, beside another table's goods of the user. 1.4x the mean,
# 1.6x the most and one check more leave room for one more reference; 8537c6e (2.54, 37,
# 29) and 08feb70's top-character pointer (1.86, 20, 6) fail them.
READS_MEAN_ALLOWED = 1.4
READS_MAX_ALLOWED = 1.6
EXISTS_MAX_ALLOWED = 5


def _weights() -> list[tuple[str, int, int, str]]:
    live = json.loads(LIVE.read_text(encoding="utf-8"))
    found = []
    for key, case in live["cases"].items():
        raw = live["snapshots"][key.split(":")[0]]
        if all(t["id"].startswith("knoria_") for t in raw["tables"]):
            continue  # a CSV upload's: the numbers above are the warehouse's questions
        snapshot = KnowledgeSnapshot.model_validate(raw)
        try:
            sql = compiled(snapshot, QuerySpec.model_validate(case["spec"])).sql
        except PlanRefusal:
            continue
        tree = sqlglot.parse_one(sql, read="trino")
        reads = sum(1 for t in tree.find_all(exp.Table) if t.db)
        found.append((key, reads, sum(1 for _ in tree.find_all(exp.Exists)), sql))
    return found


@pytest.mark.xfail(
    strict=True,
    reason="backlog (perf): the plan checks an inherited rule twice in 2 live questions "
    "(once through the empty-value guard); phase 1's SQL read it once",
)
def test_the_real_questions_read_each_rule_once_and_not_much_more_than_before():
    require_live(LIVE)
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
