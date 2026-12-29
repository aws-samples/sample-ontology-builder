"""Compare the planner's scalar and grouped sums with a loop over jobs, checks and fees.

A job can have several qualifying checks and several equal fees. Generate missing
references, zero or negative amounts, missing payments, null scores and duplicate
local job names across sites. One check has to pass both tests. The breakdowns mix
units of a date, columns of the fee and of its job, and conditions on the sum.
"""

import os
import random
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import pytest

from core.query.plan import compile_plan
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from test_plan_qualifying import (
    CHECKS,
    FEES,
    JOBS,
    LIMITS,
    LINK,
    SENDS,
    TESTS,
    TOTAL,
    knowledge,
    selected,
)
from test_query_semantics import _ran, column, loaded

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


def fees_of_a_job(known, rng):
    """What was measured of the fees that name one job: one each, two of a few, or nothing."""
    measured = rng.choice([("1:1", True, 0), ("N:1", True, 0), ("N:1", False, 1), ("N:1", None, 0)])
    fees = next(j for j in known.joins if j.id == SENDS)
    fees.cardinality, fees.parent_unique, fees.parent_repeats = measured
    return measured == ("1:1", True, 0)


def as_said(asked, rng):
    """The conditions as a writer can leave them: by the relationship named, by none, or by what
    comes after it alone. There is only one way to a job's checks and to their levels."""
    how = rng.choice(["named", "unnamed", "last step"])

    def walk(x):
        if isinstance(x, dict):
            if TESTS in x.get("via", []) and how != "named":
                x["via"] = x["via"][x["via"].index(TESTS) + 1 :] if how == "last step" else []
            for value in x.values():
                walk(value)
        elif isinstance(x, list):
            for value in x:
                walk(value)

    walk(asked["filters"])


def qualified_jobs(rows, threshold, needs_signature):
    passing = {
        level for level, lo, hi in rows[LIMITS] if hi is not None and abs(hi - lo) > threshold
    }
    return {
        tuple(key)
        for *key, age in rows[JOBS]
        if age > 0
        and any(
            key == other and ref in passing and (signed == "Y" or not needs_signature)
            for _, *other, ref, signed in rows[CHECKS]
        )
    }


def expected(rows, threshold, needs_signature, sibling, pair):
    jobs = qualified_jobs(rows, threshold, needs_signature)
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
        fees_of_a_job(known, rng)
        rows = draw(rng, pair)
        threshold = rng.randint(0, 10)
        asked = selected(sibling=sibling, pair=pair)
        asked["filters"][2]["compared"]["value"] = threshold
        if not signature:
            del asked["filters"][1]
        as_said(asked, rng)
        target = expected(rows, threshold, signature, sibling, pair)
        compiled = compile_plan(known, QuerySpec.model_validate(asked), rewrite=bool(i % 2))
        assert "EXISTS" in compiled.sql, (i, shape, compiled.sql)
        with loaded(known, rows) as db:
            db.execute("SET threads = 1")
            got = _ran(db, compiled.sql)
        assert got == target, (i, shape, rows, got, target, compiled.sql)
        counts[shape, near] += 1
    print(f"Qualifying records, seed {SEED}, {N} worlds, by shape and repeated key {dict(counts)}")


def test_breakdown_of_qualified_fees():
    rng = random.Random(SEED)
    counts = Counter()
    for i in range(N):
        pair, near, monthly, signature = (rng.choice([False, True]) for _ in range(4))
        known = knowledge(pair=pair, near=near)
        rows = draw(rng, pair)
        asked = selected(pair=pair)
        asked["measures"] = asked["measures"][-1:]
        threshold = rng.randint(0, 10)
        asked["filters"][2]["compared"]["value"] = threshold
        if not signature:
            del asked["filters"][1]
        as_said(asked, rng)
        jobs = qualified_jobs(rows, threshold, signature)
        dim = {"table": FEES, "column": "channel", "label": "Group"}
        choices = ["web", "app", None]
        if monthly:
            dim.update(column="booked", time_grain="month")
            choices = [date(2024, 12, 31), date(2025, 1, 1), date(2025, 1, 31), None]
            known.table(FEES).columns.append(column("booked", "date", "time"))
            if i % 3:
                known.metrics[0] = known.metrics[0].model_copy(update={"time_column": "booked"})
        else:
            known.table(FEES).columns.append(column("channel", "string", "code"))
        asked["dimensions"] = [dim]
        groups = {}
        fees = []
        for rid, *key, amount in rows[FEES]:
            value = rng.choice(choices)
            fees.append((rid, *key, amount, value))
            if tuple(key) in jobs:
                group = value.replace(day=1) if monthly and value is not None else value
                values = groups.setdefault(group, [])
                if amount is not None:
                    values.append(amount)
        rows[FEES] = fees
        target = [(g, sum(values) if values else None) for g, values in groups.items()]
        compiled = compile_plan(known, QuerySpec.model_validate(asked), rewrite=bool(i % 2))
        assert "EXISTS" in compiled.sql, (i, compiled.sql)
        with loaded(known, rows) as db:
            db.execute("SET threads = 1")
            got = _ran(db, compiled.sql)
        assert Counter(got) == Counter(target), (i, rows, got, target, compiled.sql)
        counts[monthly, pair, near] += 1
    print(f"Groups, seed {SEED}, {N} worlds, by month, composite key and repeat {dict(counts)}")


UNITS = {
    "day": lambda d: d,
    "week": lambda d: d - timedelta(days=d.weekday()),
    "month": lambda d: d.replace(day=1),
    "year": lambda d: d.replace(month=1, day=1),
}
DAYS = [date(2024, 12, 29), date(2024, 12, 31), date(2025, 1, 1), date(2025, 1, 31), None]
AMOUNT = {"column": {"table": FEES, "column": "amount"}}
AGE = {"column": {"table": JOBS, "column": "age", "via": [LINK]}}


def test_every_breakdown_adds_each_fee_once():
    """Up to three breakdowns at once, of sums registered or not, some limited to days or kept by
    what they come to."""
    rng = random.Random(SEED)
    counts = Counter()
    sums = {
        "metric": ({"metric": TOTAL.id}, lambda fee: fee["amount"]),
        "column": (
            {"table": FEES, "aggregation": "sum", "column": "amount"},
            lambda fee: fee["amount"],
        ),
        "doubled": (
            {
                "table": FEES,
                "aggregation": "sum",
                "expression": {"left": AMOUNT, "op": "*", "right": {"number": 2}},
            },
            lambda fee: None if fee["amount"] is None else fee["amount"] * 2,
        ),
        "with the job's age": (
            {
                "table": FEES,
                "aggregation": "sum",
                "expression": {"left": AMOUNT, "op": "+", "right": AGE},
            },
            lambda fee: None if fee["amount"] is None else fee["amount"] + fee["age"],
        ),
    }
    for i in range(N):
        pair, near, signature = (rng.choice([False, True]) for _ in range(3))
        known, rows = knowledge(pair=pair, near=near), draw(rng, pair)
        known.table(FEES).columns += [
            column("channel", "string", "code"),
            column("booked", "date", "time"),
        ]
        threshold = rng.randint(0, 10)
        asked = selected(pair=pair)
        asked["filters"][2]["compared"]["value"] = threshold
        if not signature:
            del asked["filters"][1]
        as_said(asked, rng)
        jobs = qualified_jobs(rows, threshold, signature)
        ages = {tuple(key): age for *key, age in rows[JOBS]}
        rows[FEES] = [
            (*fee, rng.choice(["web", "app", None]), rng.choice(DAYS)) for fee in rows[FEES]
        ]
        fees = [
            {"fee": rid, "age": ages[tuple(key)], "amount": amount, "channel": name, "booked": day}
            for rid, *key, amount, name, day in rows[FEES]
            if tuple(key) in jobs
        ]
        kind = rng.choice(list(sums))
        spec, number = sums[kind]
        asked["measures"] = [{**spec, "label": "Sum"}]
        by = rng.sample(["channel", "fee", "age", "booked"], rng.randint(0, 3))
        unit = rng.choice(list(UNITS))
        shown = {name: {"table": FEES, "column": name, "label": name} for name in by}
        if "age" in shown:
            shown["age"].update(table=JOBS, via=[LINK])
        if "booked" in shown:
            shown["booked"]["time_grain"] = unit
        asked["dimensions"] = list(shown.values())
        if limited := rng.random() < 0.3:
            days = {"start": "2024-12-31", "end": "2025-01-01", "quote": "2024-12-31~2025-01-01"}
            asked["period"] = {**days, "column": {"table": FEES, "column": "booked"}}
            fees = [f for f in fees if f["booked"] in DAYS[1:3]]
        if kept := bool(by) and rng.random() < 0.3:
            asked["compare"] = [{"measure": 0, "op": ">", "value": 7}]
        groups = {} if by else {(): []}
        for fee in fees:
            day = fee["booked"] and UNITS[unit](fee["booked"])
            groups.setdefault(tuple(day if name == "booked" else fee[name] for name in by), [])
            groups[tuple(day if name == "booked" else fee[name] for name in by)].append(number(fee))
        target = []
        for group, numbers in groups.items():
            values = [v for v in numbers if v is not None]
            total = sum(values) if values else None if numbers else 0
            if not kept or (total is not None and total > 7):
                target.append((*group, total))
        compiled = compile_plan(known, QuerySpec.model_validate(asked), rewrite=bool(i % 2))
        assert "EXISTS" in compiled.sql, (i, compiled.sql)
        with loaded(known, rows) as db:
            db.execute("SET threads = 1")
            got = [r[: len(by) + 1] for r in _ran(db, compiled.sql)]
        assert Counter(got) == Counter(target), (i, rows, got, target, compiled.sql)
        counts[len(by), kind, limited, kept] += 1
    print(f"Breakdowns, seed {SEED}, {N} worlds, by their number and the sum {dict(counts)}")


OF_THE_JOB = {"column": {"table": FEES, "column": "amount", "via": [SENDS]}}
ITS_AGE = {"column": {"table": JOBS, "column": "age"}}


def test_the_fees_read_from_their_jobs_are_each_added_once():
    """A job without a fee is one empty row of them. A sum that also reads the job's own number
    adds a fee once where each job was measured to have one, and is left to the join elsewhere."""
    rng = random.Random(SEED)
    counts = Counter()
    sums = {
        "column": (OF_THE_JOB, lambda fee: fee["amount"]),
        "doubled": (
            {"left": OF_THE_JOB, "op": "*", "right": {"number": 2}},
            lambda fee: None if fee["amount"] is None else fee["amount"] * 2,
        ),
        "with the job's age": (
            {"left": OF_THE_JOB, "op": "+", "right": ITS_AGE},
            lambda fee: None if fee["amount"] is None else fee["amount"] + fee["age"],
        ),
    }
    for i in range(N):
        pair, near, signature = (rng.choice([False, True]) for _ in range(3))
        known, rows = knowledge(pair=pair, near=near), draw(rng, pair)
        one_each = fees_of_a_job(known, rng)
        known.table(FEES).columns += [
            column("channel", "string", "code"),
            column("booked", "date", "time"),
        ]
        rows[FEES] = [
            (*fee, rng.choice(["web", "app", None]), rng.choice(DAYS)) for fee in rows[FEES]
        ]
        threshold = rng.randint(0, 10)
        asked = selected(sibling=True, pair=pair)
        asked["filters"][2]["compared"]["value"] = threshold
        if not signature:
            del asked["filters"][1]
        as_said(asked, rng)
        jobs = qualified_jobs(rows, threshold, signature)
        fees = []
        for *key, age in rows[JOBS]:
            of_it = [fee for fee in rows[FEES] if tuple(fee[1:-3]) == tuple(key)]
            if tuple(key) in jobs:
                for rid, *_, amount, name, day in of_it or [(None, None, None, None)]:
                    fees.append(
                        {"fee": rid, "age": age, "amount": amount, "channel": name, "booked": day}
                    )
        kind = rng.choice(list(sums))
        number, value = sums[kind]
        figure = {"table": JOBS, "aggregation": "sum", "expression": number, "label": "Sum"}
        asked["measures"] = [figure]
        by = rng.sample(["channel", "fee", "age"], rng.randint(0, 3))
        shown = [
            {"table": JOBS, "column": name, "label": name}
            if name == "age"
            else {"table": FEES, "column": name, "label": name, "via": [SENDS]}
            for name in by
        ]
        asked["dimensions"] = shown
        if limited := rng.random() < 0.3:
            days = {"start": "2024-12-31", "end": "2025-01-01", "quote": "2024-12-31~2025-01-01"}
            booked = {"table": FEES, "column": "booked", "via": [SENDS]}
            asked["period"] = {**days, "column": booked}
            fees = [f for f in fees if f["booked"] in DAYS[1:3]]
        groups = {} if by else {(): []}
        for fee in fees:
            groups.setdefault(tuple(fee[name] for name in by), []).append(value(fee))
        target = []
        for group, numbers in groups.items():
            values = [v for v in numbers if v is not None]
            target.append((*group, sum(values) if values else None if numbers else 0))
        compiled = compile_plan(known, QuerySpec.model_validate(asked), rewrite=bool(i % 2))
        once = one_each or kind != "with the job's age"
        assert ("EXISTS" in compiled.sql) == once, (i, compiled.sql)
        warned = {n.code for n in compiled.notes} & {"join.parent_repeats"}
        counts[len(by), kind, limited, once] += 1
        if not once:
            continue
        assert not warned, (i, compiled.sql)
        with loaded(known, rows) as db:
            db.execute("SET threads = 1")
            got = [r[: len(by) + 1] for r in _ran(db, compiled.sql)]
        assert Counter(got) == Counter(target), (i, rows, got, target, compiled.sql)
    print(f"Fees of their jobs, seed {SEED}, {N} worlds, by breakdowns and sum {dict(counts)}")
