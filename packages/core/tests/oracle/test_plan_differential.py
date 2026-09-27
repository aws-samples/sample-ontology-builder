"""§5.2 item 2 for the plan compiler, on the shapes it plans (M1: one table and its
parents): every generated single-table spec is a coded refusal or answers as the
interpreter counts, and the phase 1 compiler is run on the same examples beside it.

    KNORIA_ORACLE=1 KNORIA_ORACLE_EXAMPLES=10000 mise exec -- uv run pytest \\
        packages/core/tests/oracle/test_plan_differential.py -m oracle -s

The whole survey runs on the plan compiler with KNORIA_ORACLE_COMPILER=plan (a shape it
does not plan yet is then `unplanned`, neither a refusal nor a difference).

KNOWN: the differences left are the interpreter's, not the plan's, each named with why.
PENDING: the plan's own, named with the change that closes them: a period before a table's
first known partition (earliest_partition, 3ff9413) is not yet read by resolve (M3 carries
it over). Such a difference is one the example without earliest_partition does not have.
"""

import os
from collections import Counter

import pytest

from oracle.causes import diagnose
from oracle.engine import differ
from oracle.plan_survey import survey_subset

ON = os.environ.get("KNORIA_ORACLE") == "1"
N = int(os.environ.get("KNORIA_ORACLE_EXAMPLES", "1000"))
SEED = int(os.environ.get("KNORIA_ORACLE_SEED", "0"))

pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(not ON, reason="the oracle runs with KNORIA_ORACLE=1"),
]


def _known(ex, out) -> str | None:
    """A difference whose cause is the interpreter's reading, not the plan's."""
    if out.kind == "compiled_undefined" and out.undefined == "time.ambiguous":
        # §2.1: a dated partition is the meaning of a period only when the table has no
        # other date; the interpreter counts the partition key among the candidates
        # (resolve_time: every time column), so a table of a partition key and one event
        # date is ambiguous to it and not to the design.
        pay = ex.world.snapshot.table("o.pay")
        dates = [c.name for c in pay.columns if c.role == "time" and not c.partition_key]
        if pay.temporal_partition_keys and len(dates) == 1:
            return "interpreter: the partition key is a candidate date (§2.1 says it is not)"
    return None


def _pending(ex, out) -> str | None:
    """A difference the plan compiler has until it reads earliest_partition: gone when the
    example's knowledge does not hold it (the plan then answers as the interpreter does)."""
    if out.kind != "mismatch":
        return None
    tables = ex.world.snapshot.tables
    if not any(t.earliest_partition for t in tables):
        return None
    unknown = ex.world.snapshot.model_copy(
        update={"tables": [t.model_copy(update={"earliest_partition": {}}) for t in tables]}
    )
    if differ(unknown, ex.spec, ex.world.rows, "plan").kind == "match":
        return "pending: resolve does not read earliest_partition yet (M3)"
    return None


@pytest.fixture(scope="module")
def surveyed():
    s = survey_subset(N, SEED)
    print()
    print(s.report())
    causes: Counter = Counter()
    for _, ex, plan, old in s.failures:
        if plan.kind in ("mismatch", "compiled_undefined", "crash"):
            said = _known(ex, plan) or _pending(ex, plan) or plan.kind + " " + plan.detail[:70]
            causes[f"plan: {said}"] += 1
        if old.kind in ("mismatch", "compiled_undefined", "crash"):
            causes[f"phase1: {diagnose(ex, old)}"] += 1
    print("differences by cause:")
    for cause, n in causes.most_common():
        print(f"  {n:>5}  {cause}")
    return s


def test_every_single_table_spec_is_refused_or_answers_as_the_interpreter_counts(surveyed):
    unknown = [
        (seed, plan.kind, plan.detail)
        for seed, ex, plan, _ in surveyed.failures
        if plan.kind in ("mismatch", "compiled_undefined", "crash")
        and not _known(ex, plan)
        and not _pending(ex, plan)
    ]
    assert not unknown, unknown[:5]


def test_the_plan_refuses_nothing_phase_1_answers_as_the_interpreter_counts(surveyed):
    assert not surveyed.pairs[("unsupported", "match")]
    assert not surveyed.pairs[("refused_both", "match")]
