"""§5.2 item 2 and 3: every generated spec is a coded refusal or interpreter == DuckDB,
and the generator covers what it must.

M0: the current compiler fails this (the known defects), so the suite carries the
`oracle` marker and runs only with KNORIA_ORACLE=1:

    KNORIA_ORACLE=1 mise exec -- uv run pytest packages/core/tests/oracle -m oracle -s
    KNORIA_ORACLE=1 KNORIA_ORACLE_EXAMPLES=10000 mise exec -- uv run pytest \
        packages/core/tests/oracle -m oracle -s          # the nightly size

The report (coverage table, failures grouped by root cause, the smallest example of each)
is printed with -s.
"""

import math
import os
import sys
from collections import Counter, defaultdict
from datetime import date

import pytest
from hypothesis import HealthCheck, Phase, given, settings

from knoria_core.query.spec import Dimension, Gap, Measure, Period, QuerySpec
from oracle.causes import READINGS, diagnose
from oracle.engine import COMPILER, differ, execute
from oracle.generator import Example, RandomChooser, _col, _join, _table, examples, world
from oracle.interpreter import interpret
from oracle.show import show, spec_text
from oracle.survey import FAILURES, survey

ON = os.environ.get("KNORIA_ORACLE") == "1"
N = int(os.environ.get("KNORIA_ORACLE_EXAMPLES", "1000"))
SEED = int(os.environ.get("KNORIA_ORACLE_SEED", "0"))

pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(not ON, reason="the M0 oracle runs with KNORIA_ORACLE=1"),
]

# §5.2 item 3: the compiled share, and the spec fields each generated at least this often
# (50 per 10,000 examples, the nightly size; scaled for a smaller run).
COMPILED_AT_LEAST = 0.60
GATED = [
    *(f"agg.{a}" for a in ("sum", "count", "count_distinct", "avg", "min", "max")),
    "measure.metric",
    "measure.filters",
    "measure.rows_in",
    "measure.gap",
    *(
        f"derive.{d}"
        for d in (
            "share",
            "previous",
            "moving_average",
            "running_total",
            "change_rate",
            "difference",
            "ratio",
            "sum",
        )
    ),
    *(f"grain.{g}" for g in ("day", "week", "month", "year")),
    "dimension.own",
    "dimension.parent",
    "dimension.parent_bucket",
    "dimension.rows_in",
    "dimension.fill",
    *(
        f"filter.{op}"
        for op in (
            "=",
            "!=",
            "in",
            "not in",
            "like",
            "not like",
            "is null",
            "is not null",
            ">",
            "between",
        )
    ),
    "period",
    "period.column",
    "rows_in.has",
    "rows_in.lacks",
    "rows_in.within.ever",
    "rows_in.within.question",
    "top",
    "top.lowest",
    "offset",
    "top_per_group",
    "compare",
    "funnel",
    "funnel.repeated_step",
    "shape.across",
    "snapshot",
    "lookback",
]


@pytest.fixture(scope="module")
def surveyed():
    s = survey(N, SEED)
    print()
    print(s.report())
    print()
    print(failure_report(s))
    return s


def failure_report(s) -> str:
    groups: dict[str, list] = defaultdict(list)
    for seed, ex, out in s.failures:
        groups[diagnose(ex, out)].append((seed, ex, out))
    lines = [f"failures: {len(s.failures)} of {s.n}, by root cause:"]
    for name, members in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        smallest = min(
            members,
            key=lambda m: len(spec_text(m[1])) + 40 * sum(len(r) for r in m[1].world.rows.values()),
        )
        lines.append(f"  {len(members):>5}  {name}   (smallest: seed {smallest[0]})")
    return "\n".join(lines)


def test_every_generated_spec_is_refused_or_answers_as_the_interpreter_counts(surveyed):
    kinds = Counter(out.kind for _, _, out in surveyed.failures)
    assert not surveyed.failures, f"{len(surveyed.failures)} differences: {dict(kinds)}"


# On the plan compiler the shapes it does not plan yet are neither compiled nor a
# refusal: the ratio and a phase 1 pin of one of them fail for that alone (checked at
# 17fc3e5 and 2b22b01), and flip once they are planned.
UNPLANNED_YET = pytest.mark.xfail(
    COMPILER == "plan",
    strict=True,
    reason="unplanned: gap/rows_in/funnel — M3 part 4-5",
)


@UNPLANNED_YET
def test_the_generator_compiles_enough_and_covers_every_field(surveyed):
    assert surveyed.compiled_ratio >= COMPILED_AT_LEAST
    floor = max(1, math.ceil(50 * surveyed.n / 10_000))
    short = {f: surveyed.features[f] for f in GATED if surveyed.features[f] < floor}
    assert not short, f"fields generated fewer than {floor} times: {short}"


@settings(
    max_examples=int(os.environ.get("KNORIA_ORACLE_HYPOTHESIS", "200")),
    deadline=None,
    database=None,
    # One fixed draw: a known phase 1 defect (A4, fixed in 1.2) fails some draws and not
    # others, so the verdict would hang on the seed. The breadth is the 10k survey's.
    derandomize=True,
    suppress_health_check=list(HealthCheck),
    # Shrinking this grammar takes minutes; KNORIA_ORACLE_SHRINK=1 turns it on.
    phases=[Phase.generate, *([Phase.shrink] if os.environ.get("KNORIA_ORACLE_SHRINK") else [])],
)
@given(examples())
def test_hypothesis_finds_and_shrinks_the_first_difference(ex):
    out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
    assert out.kind not in FAILURES, "\n" + show(ex=ex, sql=True)


def _patch_rows_shown(monkeypatch, n: int) -> None:
    """Every loaded module's ROWS_SHOWN (the contract's and any copy of it), and the rows
    the SQL reads beyond it (compiler/order.READ, fixed at import)."""
    for name, module in list(sys.modules.items()):
        if name.startswith(("knoria_core", "oracle")) and hasattr(module, "ROWS_SHOWN"):
            monkeypatch.setattr(module, "ROWS_SHOWN", n)
        if name == "knoria_core.query.compiler.order":
            monkeypatch.setattr(module, "READ", n + 1)


def test_a_series_longer_than_the_rows_shown_keeps_its_newest_buckets(monkeypatch):
    """M5 (reviewer), T3: without top, a series cut at ROWS_SHOWN keeps the newest buckets.
    The SQL reads one row beyond them and the answer cuts it (engine.execute, as
    query/answer.py does): the expectation stands, the harness had read the SQL alone."""
    _patch_rows_shown(monkeypatch, 3)
    sales = _table("o.sales", [_col("paid_on", "date", "time"), _col("amt", "double", "measure")])
    snap = world(RandomChooser(0)).snapshot.model_copy(update={"tables": [sales], "joins": []})
    rows = {"o.sales": [(date(2026, 7, d), float(d)) for d in range(1, 7)]}
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="o.sales", aggregation="sum", column="amt", label="매출")],
        dimensions=[Dimension(table="o.sales", column="paid_on", label="일", time_grain="day")],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 6)),
    )
    want = sorted(r.values[0] for r in interpret(snap, spec, rows).rows)
    assert want == [date(2026, 7, 4), date(2026, 7, 5), date(2026, 7, 6)]
    got, _, _ = execute(snap, spec, rows)
    assert sorted(r[0] for r in got) == want


@UNPLANNED_YET
def test_a_gap_of_a_partition_key_beside_the_period_s_date_differs_by_the_pending_pruning():
    """Regression (hypothesis, 1.1 gate): a gap by the partition key paid_on, the period on
    the one event date shipped_on (C3b). The compiler reads the partitions by the
    period's range until their lag is measured, so a July shipment paid in June is not
    reported: the difference is that reading and no other."""
    pay = _table(
        "o.pay",
        [
            _col("paid_on", "string", "time", partition_key=True),
            _col("player_id", "string", "identifier"),
            _col("shipped_on", "date", "time"),
        ],
        temporal_partition_keys=["paid_on"],
        latest_partition={"paid_on": "2026-07-02"},
    )
    players = _table(
        "o.players",
        [_col("player_id", "string", "identifier")],
        role="dimension",
        key_columns=["player_id"],
        key_verified=True,
    )
    w = world(RandomChooser(0))
    snap = w.snapshot.model_copy(
        update={
            "tables": [players, pay],
            "joins": [_join("o.pay", "o.players", [("player_id", "player_id")], False)],
            "metrics": [],
        }
    )
    # Paid 8 and then 4 days after the payment before; the first of the two shipped in
    # July but paid in June's partition, which the period's range does not read.
    rows = {
        "o.players": [("p1",)],
        "o.pay": [
            ("2026-06-20", "p1", date(2026, 6, 21)),
            ("2026-06-28", "p1", date(2026, 7, 18)),
            ("2026-07-02", "p1", date(2026, 7, 3)),
        ],
    }
    gap = Gap(by="paid_on", per="player_id")
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="o.pay", aggregation="avg", label="간격", gap=gap)],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    assert [r.values for r in interpret(snap, spec, rows).rows] == [(6.0,)]
    out = differ(snap, spec, rows)
    assert (out.kind, out.actual) == ("mismatch", [(4.0,)])
    ex = Example(
        world=type(w)(**{**w.__dict__, "snapshot": snap, "rows": rows}), spec=spec, features=set()
    )
    assert diagnose(ex, out) == READINGS["prune_by_other_date"]
