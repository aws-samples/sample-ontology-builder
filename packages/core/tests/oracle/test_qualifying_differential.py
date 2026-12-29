"""Compare the planner's scalar sums with a loop over jobs, checks and fees.

A job can have several qualifying checks and several equal fees. Generate missing
references, zero or negative amounts, missing payments, null scores and duplicate
local job names across sites. One check has to pass both tests.
"""

import os
import random
import sys
from collections import Counter
from pathlib import Path

import pytest

from core.query.plan import compile_plan
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from test_plan_qualifying import CHECKS, FEES, JOBS, LIMITS, knowledge, selected
from test_query_semantics import _ran, loaded

N = int(os.environ.get("KNORIA_ORACLE_EXAMPLES", "1000"))
SEED = int(os.environ.get("KNORIA_ORACLE_SEED", "0"))
pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(
        os.environ.get("KNORIA_ORACLE") != "1", reason="the oracle runs with KNORIA_ORACLE=1"
    ),
]


def draw(rng, pair):
    keys = [
        (str(i), site) if pair else (str(i),)
        for i in range(rng.randint(1, 5))
        for site in (["east", "west"] if pair else ["here"])
    ]
    rows = {JOBS: [], CHECKS: [], FEES: [], LIMITS: []}
    for level in ["low", "high", "other"]:
        lo = rng.randint(-10, 10)
        hi = rng.choice([None, -9, 3, 0, 10])
        rows[LIMITS].append((level, lo, hi))
    for key in keys:
        rows[JOBS].append((*key, rng.choice([0, 1, 2, 3, 4])))
        for _ in range(rng.randint(0, 4)):
            ref = rng.choice(["low", "high", "high", "other", None, "absent"])
            signed = rng.choice(["Y", "Y", "N", None])
            rows[CHECKS].append((str(len(rows[CHECKS])), *key, ref, signed))
        for _ in range(rng.randint(0, 3)):
            amount = rng.choice([7, 7, 7, -2, 0, 3, None])
            rows[FEES].append((str(len(rows[FEES])), *key, amount))
    return rows


def expected(rows, threshold, needs_signature, sibling, pair):
    passing = {
        level for level, lo, hi in rows[LIMITS] if hi is not None and abs(hi - lo) > threshold
    }
    jobs = {
        tuple(key)
        for *key, age in rows[JOBS]
        if age > 0
        and any(
            key == other and ref in passing and (signed == "Y" or not needs_signature)
            for _, *other, ref, signed in rows[CHECKS]
        )
    }
    payments = [amount for _, *key, amount in rows[FEES] if tuple(key) in jobs]
    values = [v for v in payments if v is not None]
    # A sum over no inputs is zero. A sum over rows that all have no amount is NULL.
    # When reading by job, a job with no matching fee contributes one empty row.
    total = sum(values) if values else None if payments or (sibling and jobs) else 0
    return [(total,)] if pair else [(len(jobs), total)]


def test_one_fee_per_input_record():
    rng = random.Random(SEED)
    counts = Counter()
    for i in range(N):
        shape = rng.choice(["registered", "sibling", "composite"])
        near, signature = rng.choice([False, True]), rng.choice([False, True])
        pair, sibling = shape == "composite", shape == "sibling"
        known = knowledge(pair=pair, near=near)
        rows = draw(rng, pair)
        threshold = rng.randint(0, 10)
        asked = selected(sibling=sibling, pair=pair)
        asked["filters"][2]["compared"]["value"] = threshold
        if not signature:
            del asked["filters"][1]
        target = expected(rows, threshold, signature, sibling, pair)
        compiled = compile_plan(known, QuerySpec.model_validate(asked), rewrite=bool(i % 2))
        assert "EXISTS" in compiled.sql, (i, shape, compiled.sql)
        with loaded(known, rows) as db:
            db.execute("SET threads = 1")
            got = _ran(db, compiled.sql)
        assert got == target, (i, shape, rows, got, target, compiled.sql)
        counts[shape, near] += 1
    print(f"Qualifying records, seed {SEED}, {N} worlds, by shape and repeated key {dict(counts)}")
