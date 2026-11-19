from datetime import UTC, datetime

from application.knowledge.impact_reading import held_back, held_message
from core.analysis.athena import QueryResult
from core.knowledge.impact import Asked
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.query.spec import Measure, QuerySpec

BEFORE = KnowledgeSnapshot(
    project_id="p", version=3, created_at=datetime.now(UTC), analysis_runs=[],
    tables=[
        TableKnowledge(
            id="dw.sales", source_id="s", database="dw", name="sales", role="event",
            columns=[
                ColumnKnowledge(name="amt", type="bigint", role="measure"),
                ColumnKnowledge(name="fee", type="bigint", role="measure"),
            ],
        )
    ],
    joins=[], code_domains=[], concepts=[],
    metrics=[
        MetricKnowledge(
            id="dw.sales.revenue", name="revenue", label="매출", table="dw.sales",
            aggregation="sum", target_column="amt", time_column=None,
        )
    ],
)  # fmt: skip
SPEC = QuerySpec(answerable=True, measures=[Measure(metric="dw.sales.revenue", label="매출")])


def asked(confirmed=False, referenced=False):
    return [Asked("q1", "매출", SPEC, confirmed=confirmed, referenced=referenced)]


def runner(results):
    """Runs each SQL as the knowledge `snapshot` reads it: its version's result."""
    return lambda snapshot: lambda table, sql: results[snapshot.version]


def test_a_held_question_the_knowledge_breaks_is_held_back_and_named():
    after = BEFORE.model_copy(update={"version": 4, "metrics": []})
    never = runner({})
    [found] = held_back(BEFORE, after, asked(confirmed=True), never)
    assert (found.how, found.question) == ("breaks", "매출")
    assert held_message([found]).startswith("확인된 질문 1개('매출')")
    # One a reference case keeps is held as a confirmed one is; one neither is not.
    assert held_back(BEFORE, after, asked(referenced=True), never)
    assert held_back(BEFORE, after, asked(), never) == []


def test_a_held_question_with_other_sql_is_held_back_only_when_its_result_is_not_the_same():
    [revenue] = BEFORE.metrics
    after = BEFORE.model_copy(
        update={"version": 4, "metrics": [revenue.model_copy(update={"target_column": "fee"})]}
    )
    same = runner({3: QueryResult(["매출"], [["10"]], 0), 4: QueryResult(["매출"], [["10"]], 0)})
    assert held_back(BEFORE, after, asked(confirmed=True), same) == []
    other = runner({3: QueryResult(["매출"], [["10"]], 0), 4: QueryResult(["매출"], [["12"]], 0)})
    [found] = held_back(BEFORE, after, asked(confirmed=True), other)
    assert (found.how, found.compared.same) == ("changes", False)
