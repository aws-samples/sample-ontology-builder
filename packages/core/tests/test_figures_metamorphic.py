"""Adding a figure leaves the other figures' rows as they were (COMPILER-DESIGN §2.3 rule
1, ruled 2026-10-01): a breakdown's groups are the question's rows', never those of the
figures asked, so a figure with its own condition shows the same groups and values alone
and beside an unconditioned one. Held for phase 1 and the plan compiler, on DuckDB.

A condition on a partition key is the figure's period, the one defined exception (a
figure without one widens what is read): the generator leaves the partition key out by
name, and test_query_semantics pins the exception itself."""

import importlib.util
from datetime import date
from pathlib import Path

from hypothesis import assume, given, settings
from hypothesis import strategies as st

from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.plan import PlanRefusal, answer_rows, compile_plan
from knoria_core.query.spec import Condition, Measure, QuerySpec

_SEMANTICS = Path(__file__).resolve().parent / "test_query_semantics.py"
_loader = importlib.util.spec_from_file_location("_metamorphic_semantics", _SEMANTICS)
S = importlib.util.module_from_spec(_loader)
_loader.loader.exec_module(S)

ROWS = {"dw.pay": [*S.MONTHLY["dw.pay"], (date(2026, 3, 5), "u3", "web", 20.0)]}
PARTITION_KEY = "paid_on"  # left out of the conditions: the defined exception
CONDITIONS = [
    ("amt", ">=", "100"),
    ("amt", "<", "50"),
    ("platform", "=", "aos"),
    ("platform", "=", "ios"),
    ("guid", "=", "u2"),
]
assert all(column != PARTITION_KEY for column, _, _ in CONDITIONS)
BREAKDOWNS = [
    [S.PAY_BY_PLATFORM],
    [S.BY_MONTH, S.PAY_BY_PLATFORM],
    [S.BY_MONTH],
]
OTHERS = [
    Measure(table="dw.pay", aggregation="count", label="건"),
    Measure(metric="dw.pay.payers", label="결제자"),
]


def _plan(snapshot, spec, rows):
    try:
        compiled = compile_plan(snapshot, spec, today_is=date(2026, 9, 27))
    except PlanRefusal:  # refused with a code: nothing to hold; any other error fails
        return None
    ran = [list(r) for r in S._ran(S.loaded(snapshot, rows), compiled.sql)]
    own, _ = answer_rows(compiled, ran)
    return [tuple(S._plain(v) for v in r) for r in own]


def _phase1(snapshot, spec, rows):
    try:
        compile_spec(snapshot, spec)
    except CompileError:
        return None
    return S.run(snapshot, spec, rows)


@settings(max_examples=60, deadline=None)
@given(
    on=st.sampled_from(CONDITIONS),
    metric=st.booleans(),
    breakdown=st.sampled_from(BREAKDOWNS),
    other=st.sampled_from(OTHERS),
    first=st.booleans(),
)
def test_adding_an_unconditioned_figure_leaves_the_conditioned_figure_s_rows(
    on, metric, breakdown, other, first
):
    column, op, value = on
    kept = [Condition(table="dw.pay", column=column, op=op, value=value)]
    conditioned = (
        Measure(metric="dw.pay.revenue", label="매출", filters=kept)
        if metric
        else Measure(table="dw.pay", column="amt", aggregation="sum", label="매출", filters=kept)
    )
    alone = QuerySpec(
        answerable=True, measures=[conditioned], dimensions=breakdown, period=S.FEB_TO_APR
    )
    beside = alone.model_copy(
        update={"measures": [conditioned, other] if first else [other, conditioned]}
    )
    width = len(breakdown)
    at = width if first else width + 1  # the conditioned figure's column beside the other
    for run in (_phase1, _plan):
        one, both = run(S.PAYING, alone, ROWS), run(S.PAYING, beside, ROWS)
        assume(one is not None and both is not None)
        assert sorted(one, key=repr) == sorted([(*r[:width], r[at]) for r in both], key=repr), (
            run.__name__
        )
