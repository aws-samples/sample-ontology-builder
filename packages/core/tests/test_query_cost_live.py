"""What the compiled SQL of the real questions weighs (docs/local/golden/live.json, not
committed: it names a customer's tables; skipped without it): the tables each reads and
the EXISTS checks the row rules add, against the release deployed before 1.1.

Release 1.1 applies every ancestor's rule (COMPILER-DESIGN.md 2.3), which reads more by
definition: one check per reference to an entity whose rule passes down, its tables read
together. It must not read the same rule twice along one path (which made 37 table reads
and 29 EXISTS in one question, the same exclusion ten times).
"""

import json
import sys
from pathlib import Path

import sqlglot
from sqlglot import exp

from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from aliases import repeated_checks
from live_corpus import live_corpus, require_live
from test_query_semantics import compiled

from core.query.plan import PlanRefusal

LIVE = live_corpus()

# The release before 1.1 over the same compiled questions: table reads per query, mean and
# most; EXISTS per query, most.
BEFORE_READS_MEAN = 1.28
BEFORE_READS_MAX = 11
BEFORE_EXISTS_MAX = 3
# Measured on 1.1: reads mean 1.62, most 16; EXISTS most 4. Every distinct N:1 reference
# to an entity is a check of its own (a buyer and a seller): the heaviest question counts
# a character's goods, which refer to their character by client_ref and to their user by guid
# and through the character, beside another table's goods of the user. 1.4x the mean,
# 1.6x the most and one check more leave room for one more reference; a rule read twice
# along a path (2.54, 37, 29) and a top-character pointer carrying the rule (1.86, 20, 6)
# fail them.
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
