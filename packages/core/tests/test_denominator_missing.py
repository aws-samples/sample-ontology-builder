"""A ratio metric's denominator stays in the knowledge through a merge: one folded into a
published metric of the same definition leaves the ratio divided by the published one.
One missing all the same is said by its code everywhere its SQL is written: a publish
marks the metric invalid, the compiler refuses it, and the direct catalog says it left
it out; never a StopIteration, never the numerator alone."""

import logging
from datetime import date

import pytest
from test_merge import SALES, snapshot
from test_query_semantics import compiled

from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.merge import replace_source
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, MetricKnowledge
from core.knowledge.references import (
    MISSING_DENOMINATOR,
    annotate_missing_denominators,
    validate_references,
)
from core.knowledge.sql import DenominatorMissing, metric_sql
from core.knowledge.verify import verify_changed, verify_metrics
from core.query import direct
from core.query import plan as plan_compiler
from core.query.plan import PlanRefusal
from core.query.spec import QuerySpec

SALES = SALES.model_copy(
    update={"columns": [*SALES.columns, ColumnKnowledge(name="uid", type="string")]}
)


def metric(id_, **fields) -> MetricKnowledge:
    base = {
        "id": f"dw.sales.{id_}",
        "name": id_,
        "label": id_,
        "table": "dw.sales",
        "aggregation": "count_distinct",
        "target_column": "uid",
        "filters": [],
        "time_column": None,
    }
    return MetricKnowledge(**(base | fields))


def knowledge(version: int, *metrics: MetricKnowledge) -> KnowledgeSnapshot:
    return snapshot(version, *metrics).model_copy(update={"tables": [SALES]})


REVENUE = {"aggregation": "sum", "target_column": "amt"}


def test_a_denominator_folded_into_the_published_one_leaves_the_ratio_divided_by_it():
    published = knowledge(
        1, metric("payers"), metric("arppu", **REVENUE, divide_by="dw.sales.payers")
    )
    # The next analysis names them anew: its "buyers" computes what "payers" does.
    fresh = knowledge(
        2, metric("buyers"), metric("arppu_new", **REVENUE, divide_by="dw.sales.buyers")
    )

    merged = replace_source(published, fresh, "s1")

    ids = {m.id for m in merged.metrics}
    assert all(m.divide_by in ids for m in merged.metrics if m.divide_by)
    # Divided by the published payers, the new ARPPU is the published one: one metric.
    assert sorted(ids) == ["dw.sales.arppu", "dw.sales.payers"]


def test_a_ratio_left_divided_by_a_folded_id_is_divided_by_the_published_one_again():
    # What an earlier merge left: the ratio divided by an id folded away.
    dangling = knowledge(
        1, metric("payers"), metric("arppu", **REVENUE, divide_by="dw.sales.buyers")
    )
    fresh = knowledge(2, metric("buyers"), metric("arppu", **REVENUE, divide_by="dw.sales.buyers"))

    merged = replace_source(dangling, fresh, "s1")

    by_id = {m.id: m for m in merged.metrics}
    assert by_id["dw.sales.arppu"].divide_by == "dw.sales.payers"


GONE = knowledge(1, metric("arppu", **REVENUE, divide_by="dw.sales.gone"))
ARPPU = GONE.metrics[0]


def test_sql_of_a_ratio_whose_denominator_is_gone_is_a_coded_error():
    with pytest.raises(DenominatorMissing) as raised:
        metric_sql(GONE, ARPPU)
    assert raised.value.code == "metric.denominator_missing"


def test_a_publish_marks_such_a_ratio_invalid_by_the_code_whichever_check_reaches_it():
    fine = lambda sql: QueryResult(["n"], [["1"]], 0)  # noqa: E731
    [checked] = verify_metrics(GONE, fine).metrics
    assert checked.status == "invalid"
    assert checked.problems[0].startswith("[metric.denominator_missing]")
    # One identical to what the analysis verified is checked too: it was merged away.
    [kept] = verify_changed(GONE, GONE, fine).metrics
    assert kept.status == "invalid" and kept.problems[0].startswith("[metric.denominator_missing]")


SPEC = QuerySpec.model_validate(
    {"answerable": True, "reason": "", "measures": [{"metric": ARPPU.id, "label": "arppu"}]}
)


def test_both_compilers_refuse_it_by_the_code():
    with pytest.raises(PlanRefusal) as refused:
        compiled(GONE, SPEC)
    assert refused.value.code == "metric.denominator_missing"
    with pytest.raises(plan_compiler.PlanRefusal) as raised:
        plan_compiler.compile_plan(GONE, SPEC, today_is=date(2026, 9, 29))
    assert raised.value.code == "metric.denominator_missing"


def test_a_denominator_the_question_names_wrongly_is_still_an_unknown_metric():
    asked = SPEC.model_copy(
        update={
            "measures": [
                SPEC.measures[0].model_copy(
                    update={
                        "metric": None,
                        "table": "dw.sales",
                        "aggregation": "sum",
                        "column": "amt",
                        "divide_by": "dw.sales.nothing",
                    }
                )
            ]
        }
    )
    with pytest.raises(plan_compiler.PlanRefusal) as raised:
        plan_compiler.compile_plan(GONE, asked, today_is=date(2026, 9, 29))
    assert raised.value.code == "metric.unknown"


def test_the_direct_catalog_says_it_left_such_a_ratio_out(caplog):
    caplog.set_level(logging.WARNING, logger="core.query.direct")

    offered = direct.catalog(GONE)

    assert offered["metrics"] == []
    assert f"metric.denominator_missing metric={ARPPU.id}" in caplog.text


@pytest.mark.parametrize("path", ["all", "changed", "same"])
@pytest.mark.parametrize(
    "problem",
    [
        MISSING_DENOMINATOR + "missing before restoration",
        "[metric.denominator_missing] missing before restoration",
        None,  # The previous bug published invalid with no problems after removing its warning.
    ],
)
def test_restored_ratio_becomes_queryable_only_after_a_new_successful_check(path, problem):
    ratio = ARPPU.model_copy(update={"status": "invalid", "problems": [problem] if problem else []})
    restored = knowledge(2, ratio, metric("gone"))
    # Read-time cleanup alone must not invent a valid verdict.
    assert annotate_missing_denominators(restored).metrics[0].status == "invalid"
    planned = []

    def query(sql):
        planned.append(sql)
        return QueryResult(["plan"], [["ok"]], 0)

    if path == "all":
        checked = verify_metrics(restored, query)
    else:
        fresh = restored if path == "same" else knowledge(2, metric("gone"))
        checked = verify_changed(restored, fresh, query)
    checked = validate_references(checked, GONE)
    current = next(m for m in checked.metrics if m.id == ARPPU.id)
    assert current.status == "valid" and current.problems == []
    assert f"EXPLAIN {metric_sql(checked, current)}" in planned
    assert compiled(checked, SPEC)
    assert restored.metrics[0] == ratio


def test_restoration_does_not_hide_other_definite_errors():
    other = "집계 단위를 확인하지 못했습니다"
    restored = knowledge(
        2,
        ARPPU.model_copy(
            update={
                "status": "invalid",
                "problems": [MISSING_DENOMINATOR + "gone", other],
            }
        ),
        metric("gone"),
    )
    checked = verify_changed(
        restored, knowledge(2, metric("gone")), lambda _: QueryResult([], [], 0)
    )
    checked = validate_references(checked, GONE)
    ratio = checked.metrics[0]
    assert ratio.status == "invalid" and ratio.problems == [other]
    with pytest.raises(PlanRefusal):
        compiled(checked, SPEC)


@pytest.mark.parametrize("transient", [False, True])
def test_restoration_does_not_mark_a_failed_or_unavailable_explain_valid(transient):
    restored = knowledge(
        2,
        ARPPU.model_copy(update={"problems": [MISSING_DENOMINATOR + "gone"]}),
        metric("gone"),
    )

    def failing(_):
        raise QueryFailed("source refused", transient=transient)

    checked = verify_changed(restored, knowledge(2, metric("gone")), failing)
    ratio = validate_references(checked, GONE).metrics[0]
    assert ratio.status == "invalid" and ratio.problems
    assert bool(ratio.unverified) is transient


def test_a_read_warning_is_replaced_by_a_real_failure_when_denominator_is_still_missing():
    warned = annotate_missing_denominators(GONE)

    def no_plan(_):
        pytest.fail("Missing denominator must be detected before querying the source")

    [ratio] = verify_metrics(warned, no_plan).metrics
    assert ratio.status == "invalid"
    assert ratio.problems[0].startswith("[metric.denominator_missing]")
    assert not any(p.startswith(MISSING_DENOMINATOR) for p in ratio.problems)
