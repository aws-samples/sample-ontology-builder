"""The generator's coverage matrix as a gate (oracle/coverage.py), and the differential
survey over the same draws on both compilers, run on the executor that answers as
Trino does (trino_duckdb.py).

    KNORIA_ORACLE=1 KNORIA_ORACLE_EXAMPLES=10000 mise exec -- uv run pytest \\
        packages/core/tests/oracle/test_coverage.py -m oracle -s

Every reachable cell is drawn (planned or refused with a code); one the plan plans is
planned FLOOR times in 10k, or the guided draws aimed at it GIVE_UP times (what is left
is the plan's refusing, printed). Without KNORIA_ORACLE, each reachable field, type and
position is checked to be one the targeted draws can make: an edit of the generator that
narrows it fails in the suite.
"""

import os
from collections import Counter

import pytest

from oracle.coverage import (
    FLOOR,
    GIVE_UP,
    UNIVERSE,
    Coverage,
    fields_of,
    guided,
    report,
)
from oracle.engine import Outcome, differ
from oracle.generator import RandomChooser, targeted_example

ON = os.environ.get("KNORIA_ORACLE") == "1"
N = int(os.environ.get("KNORIA_ORACLE_EXAMPLES", "10000"))
SEED = int(os.environ.get("KNORIA_ORACLE_SEED", "0"))
FAILURES = ("mismatch", "compiled_undefined", "crash")


def test_every_reachable_field_type_and_position_is_one_a_draw_can_make():
    """Spec-side, no compiler: each (field, type, position) of the universe is made by a
    draw aimed at it within a few seeds. A period of no column of its own is typed by the
    plan's binding (the measure's time), so it is left to the oracle run."""
    missing = []
    for cell in sorted({c[1:] for c in UNIVERSE if c[1] != "period"}):
        shapes = sorted(c[0] for c in UNIVERSE if c[1:] == cell)
        made = False
        for shape in shapes[:3]:
            for i in range(12):
                ex = targeted_example(RandomChooser(7_000_000 + i), (shape, *cell))
                found = {(f, t or "-", p) for f, t, p in fields_of(ex.world.snapshot, ex.spec)}
                if cell in found:
                    made = True
                    break
            if made:
                break
        if not made:
            missing.append(cell)
    assert not missing, missing


@pytest.fixture(scope="module")
def surveyed():
    cov = Coverage(N)
    plan, old = Counter(), Counter()
    failures = []
    for i, name, ex in guided(N, SEED, cov):
        p = _differ(ex, "plan")
        o = _differ(ex, "phase1")
        plan[p.kind] += 1
        old[o.kind] += 1
        if p.kind in FAILURES or o.kind in FAILURES:
            failures.append((i, name, ex, p, o))
    print()
    print(report(cov, _floor()))
    print()
    print("plan  ", dict(sorted(plan.items())))
    print("phase1", dict(sorted(old.items())))
    causes: Counter = Counter()
    for _, _, _, p, o in failures:
        if p.kind in FAILURES:
            causes[f"plan {p.kind}: {p.detail[:80]}"] += 1
        if o.kind in FAILURES:
            causes[f"phase1 {o.kind}: {o.detail[:80]}"] += 1
    dump = os.environ.get("KNORIA_ORACLE_DUMP")
    if dump:
        import pickle

        with open(dump, "wb") as f:
            pickle.dump(failures, f)
    print("failures by cause:")
    for cause, n in causes.most_common(40):
        print(f"  {n:>5}  {cause}")
    return cov, failures


def _differ(ex, compiler: str) -> Outcome:
    """The outcome, or the interpreter's own crash (an oracle bug, not a compiler's: the
    survey goes on and names it)."""
    try:
        return differ(ex.world.snapshot, ex.spec, ex.world.rows, compiler)
    except Exception as error:
        return Outcome("crash", f"interpreter {type(error).__name__}: {error}")


def _floor() -> int:
    return max(1, FLOOR * N // 10_000)


@pytest.mark.oracle
@pytest.mark.skipif(not ON, reason="the oracle runs with KNORIA_ORACLE=1")
def test_every_reachable_cell_is_drawn_and_planned_or_aimed_at_to_the_end(surveyed):
    cov, _ = surveyed
    assert not cov.holes(), cov.holes()[:10]
    thin = [c for c, n in cov.below(_floor()) if cov.aimed[c] < GIVE_UP]
    assert not thin, thin[:10]


@pytest.mark.oracle
@pytest.mark.skipif(not ON, reason="the oracle runs with KNORIA_ORACLE=1")
def test_a_refusal_of_a_drawn_cell_is_coded(surveyed):
    """A cell the plan refuses is refused with a code, never an exception's name."""
    cov, _ = surveyed
    uncoded = {k for codes in cov.codes.values() for k in codes if "." not in k}
    assert not uncoded, uncoded


@pytest.mark.oracle
@pytest.mark.skipif(not ON, reason="the oracle runs with KNORIA_ORACLE=1")
def known(ex) -> str:
    """A class of difference ruled and scheduled, named so that any other still fails."""
    spec = ex.spec
    if spec.over is not None and any(d.time_grain for d in spec.over.dimensions):
        # Q1 (e5, 2026-10-01): an inner query's time bucket walks the calendar of the
        # question's period for each subject its figure counts (D9 by over.inner); both
        # compilers give only the groups with rows. A on both, 0 live: 6.2.
        return "Q1: inner calendar, 6.2"
    tables = {m.table for m in spec.measures if m.table} | {
        next((x.table for x in ex.world.snapshot.metrics if x.id == m.metric), "")
        for m in spec.measures
        if m.metric
    }
    first = [ex.world.snapshot.table(t).earliest_partition for t in tables if t]
    if (
        len(tables - {""}) > 1
        and spec.period is None
        and any(d.time_grain for d in spec.dimensions)
        and any(first)
    ):
        # Found 2026-10-02, on main as on 6.1 (not a regression): figures of several
        # tables by a time bucket, no period, one table's first partition after the
        # bucket: both compilers 0, D6 NULL (not covered). For e5's ruling.
        return "D6: across bucket before a part's first partition, both compilers 0"
    return ""


def test_the_guided_draws_answer_as_the_interpreter_counts_on_the_plan(surveyed):
    _, failures = surveyed
    wrong = [
        (i, name, p.kind, p.detail[:160])
        for i, name, ex, p, _ in failures
        if p.kind in FAILURES and not known(ex)
    ]
    assert not wrong, wrong[:5]
