"""A literal click on a metric choice is scoped to that decision and cannot rewrite a measure."""

from datetime import date

import pytest
from test_query import FakeModel
from test_query_semantics import column, snapshot, table

from core.analysis.athena import QueryResult
from core.knowledge.model import MetricKnowledge, NameCollision
from core.query.answer import answer
from core.query.metric_choice import answered_namesake, metric_reply, namesake_choice
from core.query.spec import Condition, Measure, QuerySpec


@pytest.fixture(
    params=[
        ("en", "Average travel for the pump?", "Average pump travel", "Maximum pump travel"),
        ("ko", "펌프 이동 평균을 알려줘", "평균 펌프 이동 거리", "최대 펌프 이동 거리"),
    ]
)
def published(request):
    language, question, avg_name, max_name = request.param
    data = table("work.checks", [column("timing", "double", "measure")])
    metrics = [
        MetricKnowledge(
            id="work.checks." + op,
            name=op,
            table=data.id,
            label=label,
            aggregation=op,
            target_column="timing",
            time_column=None,
        )
        for op, label in (("avg", avg_name), ("max", max_name))
    ]
    known = snapshot(
        [data],
        metrics=metrics,
        name_collisions=[NameCollision(word="ms", metrics=[m.id for m in metrics])],
    )
    known.base_language = language
    spec = QuerySpec(answerable=True, measures=[Measure(metric=metrics[0].id, label=avg_name)])
    unpicked, asking, _ = namesake_choice(known, spec, question)
    assert asking is not None and not unpicked.answerable
    return known, question, spec, unpicked, asking


def test_only_the_metric_actually_picked_can_run_from_the_authored_choice(published):
    known, question, spec, unpicked, asking = published
    # The original question still asks for a choice. A writer can return the same
    # choice structure itself on the reply; the calculation and scope still go through answer().
    assert answered_namesake(known, unpicked, question) is unpicked
    sql = []

    def read(_table, query):
        sql.append(query)
        return QueryResult(["m0"], [["25"]], 0)

    with metric_reply.set((asking, asking.options[0])):
        done = answer(
            question,
            known,
            client=FakeModel(unpicked.model_dump(mode="json")),
            model_id="test",
            run_sql=read,
            today=date(2026, 10, 20),
            agree=False,
        )
    assert done.status == "answered" and done.rows == [["25"]]
    assert len(sql) == 1 and "avg(" in sql[0].lower() and '"timing"' in sql[0]
    with metric_reply.set((asking, asking.options[1])):
        assert answered_namesake(known, unpicked, question) is unpicked
    assert not namesake_choice(known, spec, question)[0].answerable


def test_extra_requirements_and_changed_options_keep_the_clarification(published):
    known, question, spec, unpicked, asking = published
    metric = known.metrics[0]
    condition = Condition(table=metric.table, column="timing", op=">", value="30")
    variants = [
        unpicked.model_copy(update={"lacks": ["period"]}),
        unpicked.model_copy(update={"measures": [*spec.measures, *spec.measures]}),
        unpicked.model_copy(
            update={"measures": [spec.measures[0].model_copy(update={"filters": [condition]})]}
        ),
        unpicked.model_copy(update={"clarify": asking.model_copy(update={"term": "other"})}),
    ]
    with metric_reply.set((asking, asking.options[0])):
        for variant in variants:
            assert answered_namesake(known, variant, question) is variant
        assert (
            answered_namesake(
                known.model_copy(update={"metrics": known.metrics[1:]}), unpicked, question
            )
            is unpicked
        )
