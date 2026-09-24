from datetime import UTC, datetime

from knoria_core.knowledge.edit import ColumnUpdate, apply_changes
from knoria_core.knowledge.impact import reached
from knoria_core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)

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
