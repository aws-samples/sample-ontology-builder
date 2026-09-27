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

from knoria_core.query.spec import Dimension, Measure, Period, QuerySpec
from oracle.causes import diagnose
from oracle.engine import differ, execute
from oracle.generator import RandomChooser, _col, _table, examples, world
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


def test_the_generator_compiles_enough_and_covers_every_field(surveyed):
    assert surveyed.compiled_ratio >= COMPILED_AT_LEAST
    floor = max(1, math.ceil(50 * surveyed.n / 10_000))
    short = {f: surveyed.features[f] for f in GATED if surveyed.features[f] < floor}
    assert not short, f"fields generated fewer than {floor} times: {short}"


@settings(
    max_examples=int(os.environ.get("KNORIA_ORACLE_HYPOTHESIS", "200")),
    deadline=None,
    database=None,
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
