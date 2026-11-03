"""Snapshot proposals and registry candidates use the same computation decision."""

from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.expansion_basis import metric_decision_needed
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.registration_review import candidate_view
from core.analysis.interpret import Filter
from core.knowledge.edit import MetricAdd, MetricDefinition, computation
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.knowledge.registration import snapshot_decisions


def known():
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 10, 1, tzinfo=UTC),
        analysis_runs=["r1"],
        tables=[
            TableKnowledge(
                id="db.items",
                source_id="s",
                database="db",
                name="items",
                key_columns=["id"],
                key_verified=True,
                columns=[
                    ColumnKnowledge(name="id", type="string"),
                    ColumnKnowledge(name="state", type="string"),
                    ColumnKnowledge(name="created_at", type="timestamp"),
                ],
            )
        ],
        metrics=[
            MetricKnowledge(
                id="db.items.count",
                name="count",
                label="Count",
                table="db.items",
                aggregation="count",
                target_column=None,
                time_column=None,
                filters=[Filter(column="state", op="is not null", value="")],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[],
    )


def change_for(metric):
    return MetricAdd(
        table=metric.table,
        name=metric.name,
        definition=MetricDefinition.model_validate(
            metric.model_dump(include=set(MetricDefinition.model_fields))
        ),
    )


def observe(registry, change):
    return registry.observe(
        "p",
        change,
        source_kind="analysis",
        source_id="s",
        content_version="2",
        locator="metric",
        extractor="test",
        run_id="r2",
        knowledge_version=1,
    )


@pytest.mark.parametrize(
    ("changes", "needed"),
    [
        ({"label": "Renamed"}, False),
        ({"aggregation": "count_distinct", "target_column": "id"}, False),
        ({"filters": [Filter(column="state", op="is not null", value=[])]}, False),
        ({"filters": [Filter(column="state", op="is null", value="")]}, True),
        ({"time_column": "created_at"}, True),
        ({"aggregation": "count_distinct", "target_column": "state"}, True),
    ],
)
def test_proposal_and_registry_agree_without_rewriting_the_snapshot(changes, needed):
    snapshot = known()
    current = snapshot.metrics[0]
    proposed = current.model_copy(update=changes)
    snapshot.metrics = [current.model_copy(update={"proposed": proposed})]
    before = snapshot.model_dump()
    change = change_for(proposed)
    assert metric_decision_needed(change, snapshot) is needed
    assert bool(snapshot_decisions(snapshot)) is needed

    registry = ExpansionRegistry(InMemoryExpansionRepository(), InMemoryArtifactStore())
    candidate = observe(registry, change)
    assert candidate_view(registry, "p", candidate, snapshot).status == (
        "open" if needed else "adopted"
    )
    assert registry.candidate("p", candidate.id).status == "open"
    assert snapshot.model_dump() == before


def test_a_declined_computation_stays_declined_when_its_spelling_changes():
    snapshot = known()
    declined = snapshot.metrics[0].model_copy(
        update={"filters": [Filter(column="state", op="=", value="On")]}
    )
    snapshot.metrics[0].declined = [computation(declined)]
    equivalent = declined.model_copy(
        update={
            "aggregation": "count_distinct",
            "target_column": "id",
            "filters": [Filter(column="state", op="in", value=["On", "On"])],
        }
    )
    change = change_for(equivalent)
    snapshot.metrics[0].proposed = equivalent
    assert not metric_decision_needed(change, snapshot)
    assert snapshot_decisions(snapshot) == []
    registry = ExpansionRegistry(InMemoryExpansionRepository(), InMemoryArtifactStore())
    candidate = observe(registry, change)
    assert candidate_view(registry, "p", candidate, snapshot).status == "rejected"
    changed = equivalent.model_copy(
        update={"filters": [Filter(column="state", op="in", value=["On", "Off"])]}
    )
    assert metric_decision_needed(change_for(changed), snapshot)
