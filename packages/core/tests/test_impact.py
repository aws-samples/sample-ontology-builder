from datetime import UTC, datetime

from core.knowledge.edit import ColumnUpdate, apply_changes
from core.knowledge.impact import Asked, reached, reread
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.query.spec import Measure, QuerySpec

SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=3,
    created_at=datetime.now(UTC),
    analysis_runs=[],
    tables=[
        TableKnowledge(
            id="dw.sales",
            source_id="s",
            database="dw",
            name="sales",
            role="event",
            columns=[
                ColumnKnowledge(name="amt", type="bigint", role="measure"),
                ColumnKnowledge(name="guid", type="string", role="identifier"),
            ],
        )
    ],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[
        MetricKnowledge(
            id="dw.sales.revenue",
            name="revenue",
            label="매출",
            table="dw.sales",
            aggregation="sum",
            target_column="amt",
            time_column=None,
        )
    ],
)


def test_a_changed_column_reaches_the_metric_that_sums_it_and_nothing_else():
    after = apply_changes(
        SNAPSHOT, [ColumnUpdate(table="dw.sales", column="amt", label="결제금액")]
    )
    found = reached(SNAPSHOT, after)
    assert [(r.kind, r.id, r.how, r.through) for r in found] == [
        ("column", "dw.sales.amt", "changed", ""),
        ("metric", "dw.sales.revenue", "depends", "결제금액"),
    ]


# As the answer path keeps it: its metric already read by the question's sense of time.
SAID_PERIOD = QuerySpec(
    answerable=True,
    measures=[Measure(metric="dw.sales.revenue", label="매출")],
    time_sense="period",
)


def test_a_saved_question_is_read_again_as_the_answer_path_compiles_it():
    """Its sense of time read as the answer path reads it (settle.by_sense) before the plan,
    which refuses a spec field no one consumed."""
    after = apply_changes(
        SNAPSHOT, [ColumnUpdate(table="dw.sales", column="amt", label="결제금액")]
    )
    [read] = reread(SNAPSHOT, after, [Asked("q1", "매출", SAID_PERIOD)])
    assert (read.how, read.error) == ("same", "")
    assert read.after_sql and read.table == "dw.sales"


def test_a_question_the_plan_refuses_after_the_change_breaks_with_its_code():
    after = SNAPSHOT.model_copy(update={"metrics": []})
    plain = SAID_PERIOD.model_copy(update={"time_sense": "unstated"})
    [read] = reread(SNAPSHOT, after, [Asked("q1", "매출", plain, confirmed=True)])
    assert (read.how, read.after_sql) == ("breaks", "")
    assert read.error.startswith("[metric.unknown] ")
    # A sense of time stated of a metric the change removed: the metric is unknown, not a
    # figure of no time (2026-10-24: a sense refusal hid an unknown id from its repair).
    [read] = reread(SNAPSHOT, after, [Asked("q1", "매출", SAID_PERIOD, confirmed=True)])
    assert (read.how, read.error[: read.error.index("]") + 1]) == ("breaks", "[metric.unknown]")
