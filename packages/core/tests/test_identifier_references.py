"""Remapping a model's table references: nothing to rename leaves the model as it is."""

from datetime import UTC, datetime

from core.knowledge.identifier_references import remap_references
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge


def test_nothing_to_rename_is_the_model_itself_not_a_copy_of_every_node():
    """2026-10-21: a publish's registration copied its whole active snapshot to rename no
    table (650 MB, 8 s on a 233-table project), and the worker ran out of time."""
    metric = MetricKnowledge(
        id="t.m",
        name="m",
        label="m",
        table="t",
        aggregation="count",
        target_column=None,
        time_column=None,
    )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 10, 21, tzinfo=UTC),
        analysis_runs=[],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[metric],
    )
    assert remap_references(snapshot, {}) is snapshot
    assert remap_references(snapshot, {"t": "u"}).metrics[0].table == "u"
