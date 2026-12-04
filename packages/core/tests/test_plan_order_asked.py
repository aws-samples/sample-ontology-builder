"""The order a question asks (definition table order.asked): the first n ranked by the figure
it names (`top.measure`), the rows shown by the figure and direction it names (`sort`),
the measures kept in the order the question lists its columns. Each answer is the
interpreter's too (oracle/engine.differ)."""

import sys
from pathlib import Path

import pytest
from test_query_semantics import SHOP, SHOP_ROWS, run

from core.query.plan import PlanRefusal, compile_plan
from core.query.review import _shown
from core.query.spec import Derived, Dimension, Measure, QuerySpec, Sort, Top

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ

# By country on the newest day: revenue KR 14, JP 7, US 3, none 2; payers 2, 1, 1, 1; the
# computed figure (payers - revenue) -12, -6, -2, -1: ranked the other way round.
BY_COUNTRY = Dimension(table="dw.sales", column="country_cd", label="국가")
FIGURES = [
    Measure(metric="dw.sales.revenue", label="매출"),
    Measure(metric="dw.sales.payers", label="결제자"),
    Measure(label="차이", derive=Derived(op="difference", of=1, other=0)),
]


def _asked(**fields) -> QuerySpec:
    return QuerySpec(answerable=True, measures=FIGURES, dimensions=[BY_COUNTRY], **fields)


def _matches(spec: QuerySpec) -> None:
    outcome = differ(SHOP, spec, SHOP_ROWS)
    assert outcome.kind == "match", outcome


def test_with_no_order_asked_the_first_measure_ranks_as_before():
    spec = QuerySpec(answerable=True, measures=FIGURES[:2], dimensions=[BY_COUNTRY])
    assert [r[0] for r in run(SHOP, spec, SHOP_ROWS)] == ["KR", "JP", "US", None]
    _matches(spec)


def test_with_no_order_asked_the_figure_the_others_make_ranks():
    # The computed figure is the answer's final one, its inputs before it (a ratio of two
    # amounts shown by its numerator was out of order).
    spec = _asked()
    assert [(r[0], r[3]) for r in run(SHOP, spec, SHOP_ROWS)] == [
        (None, -1.0),
        ("US", -2.0),
        ("JP", -6.0),
        ("KR", -12.0),
    ]
    _matches(spec)
    ratio = QuerySpec(
        answerable=True,
        measures=[*FIGURES[:2], Measure(label="비율", derive=Derived(op="ratio", of=0, other=1))],
        dimensions=[BY_COUNTRY],
    )
    # revenue / payers: KR 7, JP 7, US 3, none 2; KR and JP tied, then by the country.
    assert [r[0] for r in run(SHOP, ratio, SHOP_ROWS)] == ["JP", "KR", "US", None]
    _matches(ratio)


def test_the_first_n_are_ranked_by_the_computed_figure_the_question_names():
    spec = _asked(top=Top(n=2, measure=2))
    assert [(r[0], r[3]) for r in run(SHOP, spec, SHOP_ROWS)] == [(None, -1.0), ("US", -2.0)]
    _matches(spec)
    lowest = _asked(top=Top(n=1, measure=2, lowest=True))
    assert [r[0] for r in run(SHOP, lowest, SHOP_ROWS)] == ["KR"]
    _matches(lowest)


def test_every_row_is_shown_in_the_order_asked():
    spec = _asked(sort=Sort(measure=2, lowest=True))
    assert [r[3] for r in run(SHOP, spec, SHOP_ROWS)] == [-12.0, -6.0, -2.0, -1.0]
    _matches(spec)
    highest = _asked(sort=Sort(measure=1))
    assert [r[0] for r in run(SHOP, highest, SHOP_ROWS)][:1] == ["KR"]
    _matches(highest)


def test_the_first_n_by_one_figure_are_shown_in_the_order_of_another():
    spec = _asked(top=Top(n=2), sort=Sort(measure=2))
    # The two highest by revenue (KR, JP), shown by the computed figure, highest first.
    assert [(r[0], r[3]) for r in run(SHOP, spec, SHOP_ROWS)] == [("JP", -6.0), ("KR", -12.0)]
    _matches(spec)


@pytest.mark.parametrize(
    "fields", [{"top": Top(n=1, measure=3)}, {"sort": Sort(measure=5)}], ids=["top", "sort"]
)
def test_an_order_by_a_measure_the_spec_has_not_is_refused(fields):
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(SHOP, _asked(**fields))
    assert refused.value.code == "order.index"


def test_the_reviewer_reads_the_ranks_by_the_figure_ranked():
    assert _shown(_asked(top=Top(n=2, measure=2)), {}).startswith("차이 높은 순")
