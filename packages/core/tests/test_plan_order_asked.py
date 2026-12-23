"""The order a question asks (definition table order.asked): the first n ranked by the figure
it names (`top.measure`), the rows shown by the figure and direction it names (`sort`),
the measures kept in the order the question lists its columns. Each answer is the
interpreter's too (oracle/engine.differ)."""

import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from test_held_answer import NoModel, Writes
from test_query_semantics import BY_MONTH, MONTHLY, PAYING, SHOP, SHOP_ROWS, TODAY, on_duck, run

from core.query.answer import answer
from core.query.intent import tool_spec
from core.query.period_order import newest_grain
from core.query.plan import PlanRefusal, compile_plan
from core.query.requested_entity import entity_reply_words
from core.query.review import _shown
from core.query.service_choice import asked_by_person
from core.query.spec import (
    Derived,
    Dimension,
    InnerQuery,
    Measure,
    QuerySpec,
    Sort,
    Top,
    TopPerGroup,
)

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


def monthly(**fields):
    return QuerySpec(
        answerable=True,
        dimensions=[BY_MONTH],
        measures=[Measure(metric="dw.pay.revenue", label="Total")],
        **fields,
    )


def test_explicit_order_uses_the_month_and_survives_storage():
    given = monthly(newest_period_first=True)
    restored = QuerySpec.model_validate_json(given.model_dump_json())
    source = {"dw.pay": [*MONTHLY["dw.pay"], (date(2026, 1, 12), "B", "ios", 450.0)]}
    actual = run(PAYING, restored, source)
    assert differ(PAYING, restored, source).kind == "match"
    assert actual == [
        (date(2026, 4, 1), 330.0),
        (date(2026, 2, 1), 100.0),
        (date(2026, 1, 1), 500.0),
    ]
    assert run(PAYING, monthly(), source) == list(reversed(actual))
    ranked = monthly(sort=Sort(measure=0, lowest=True))
    assert run(PAYING, ranked, source) == [actual[1], actual[0], actual[2]]


def test_newest_day_first_cuts_the_oldest_period_at_the_row_limit():
    start = date(2015, 1, 1)
    dim = BY_MONTH.model_copy(update={"time_grain": "day"})
    series = monthly(newest_period_first=True).model_copy(update={"dimensions": [dim]})
    data = {"dw.pay": [(start + timedelta(days=i), "P", "A", i % 13) for i in range(1005)]}
    actual = answer(
        "Daily revenue, newest day first.",
        PAYING,
        client=NoModel(),
        model_id="local",
        engine=Writes([series]),
        run_sql=on_duck(PAYING, data),
        today=TODAY,
        check=False,
    )
    assert actual.status == "answered"
    assert [row[0] for row in actual.rows] == [
        (start + timedelta(days=i)).isoformat() for i in range(1004, 4, -1)
    ]


OF_MONTHS = InnerQuery(
    measures=[Measure(metric="dw.pay.revenue", label="R")], dimensions=[BY_MONTH]
)


@pytest.mark.parametrize(
    "changes",
    [
        {"sort": Sort(measure=0)},
        {"top": Top(n=2)},
        {"offset": 1},
        {"top_per_group": TopPerGroup(dimension=0, n=1)},
        {"dimensions": []},
        {"dimensions": [BY_MONTH.model_copy(update={"time_grain": None})]},
        {
            "over": OF_MONTHS,
            "measures": [Measure(table="over", column="m0", aggregation="max", label="M")],
            "dimensions": [Dimension(table="over", column="d0", label="Month", time_grain="month")],
        },
    ],
    ids=["sort", "top", "offset", "first_of_each", "no_axis", "no_grain", "over"],
)
def test_calendar_order_never_substitutes_for_a_rank_or_an_absent_axis(changes):
    with pytest.raises(PlanRefusal) as error:
        compile_plan(PAYING, monthly(newest_period_first=True).model_copy(update=changes))
    assert (error.value.code, error.value.params) == (
        "plan.unplanned",
        {"field": "newest_period_first"},
    )


def test_only_a_calendar_order_request_enables_the_writer_field():
    field = "newest_period_first"
    assert field not in tool_spec()["toolSpec"]["inputSchema"]["json"]["properties"]
    assert field in tool_spec(period_order=True)["toolSpec"]["inputSchema"]["json"]["properties"]
    assert newest_grain("Show results by month, most recent month first.") == "month"
    assert newest_grain("Show the weeks from newest to oldest.") == "week"
    assert newest_grain("월을 최신순으로 표시해 주세요.") == "month"
    assert newest_grain("月を新しい順に表示してください。") == "month"
    assert newest_grain("Take the five most recent months.") is None
    assert newest_grain("The notes say 'newest month first'.") is None
    assert newest_grain("Don't return the newest month first.") is None
    assert newest_grain("Do not show the newest month first.") is None
    with entity_reply_words(["Oldest month first."], question="Show the newest month first."):
        assert newest_grain("rewritten words") is None
    with asked_by_person("List the monthly totals."):
        assert newest_grain("Show the newest month first.") is None
