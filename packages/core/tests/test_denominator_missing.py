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

from knoria_core.analysis.athena import QueryResult
from knoria_core.knowledge.merge import replace_source
from knoria_core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, MetricKnowledge
from knoria_core.knowledge.sql import DenominatorMissing, metric_sql
from knoria_core.knowledge.verify import verify_changed, verify_metrics
from knoria_core.query import direct
from knoria_core.query import plan as plan_compiler
from knoria_core.query.plan import PlanRefusal
from knoria_core.query.spec import QuerySpec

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
    caplog.set_level(logging.WARNING, logger="knoria_core.query.direct")

    offered = direct.catalog(GONE)

    assert offered["metrics"] == []
    assert f"metric.denominator_missing metric={ARPPU.id}" in caplog.text
