"""Every new knowledge artifact closes its derived and executable references."""

import json
from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import (
    InMemoryKnowledgeRepository,
    load_snapshot,
    prepare_snapshot,
    promote_version,
    publish_version,
)
from core.knowledge.integrity_errors import KnowledgeIntegrityError
from core.knowledge.model import (
    ColumnKnowledge,
    DefinitionPair,
    KnowledgeSnapshot,
    MetricComputation,
    MetricKnowledge,
    NameCollision,
    TableKnowledge,
)


def snapshot(version=1):
    return KnowledgeSnapshot(
        project_id="p", version=version, created_at=datetime.now(UTC), analysis_runs=[],
        tables=[
            TableKnowledge(
                id="dw.items", source_id="source", database="dw", name="items",
                columns=[ColumnKnowledge(name="id", type="bigint")],
            )
        ],
        joins=[], code_domains=[], concepts=[],
        metrics=[
            MetricKnowledge(
                id="items", name="items", label="Items", table="dw.items",
                aggregation="count", target_column=None, time_column=None,
            )
        ],
    )  # fmt: skip


def stale(snapshot):
    return snapshot.model_copy(
        update={
            "definition_pairs": [DefinitionPair(metrics=("items", "removed"))],
            "name_collisions": [NameCollision(word="items", metrics=["items", "removed"])],
        }
    )


@pytest.mark.parametrize("origin", ["analysis:r", "change:c", "translate:en", "restore:1"])
@pytest.mark.parametrize("candidate", [False, True])
def test_publication_normalizes_before_writing_any_knowledge_artifact(origin, candidate):
    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    original = stale(snapshot())
    before = original.model_dump_json()
    version = publish_version(
        artifacts,
        knowledge,
        original,
        origin=origin,
        applied="approved",
        replaces=None,
        candidate=candidate,
    )
    stored = load_snapshot(artifacts, version)
    assert stored.definition_pairs == [] and stored.name_collisions == []
    assert stored.metrics == original.metrics
    assert original.model_dump_json() == before
    assert knowledge.pointer("p") == (None if candidate else version.version)
    assert json.loads(artifacts.get_json(version.snapshot_key))["definition_pairs"] == []


def test_a_historical_executable_defect_blocks_writes_and_promotion_even_when_forced():
    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    first = publish_version(
        artifacts, knowledge, snapshot(), origin="test", applied="approved", replaces=None
    )
    second = snapshot(2)
    second.tables[0].label = "Candidate"
    candidate = publish_version(
        artifacts,
        knowledge,
        second,
        origin="test",
        applied="approved",
        replaces=1,
        candidate=True,
    )
    broken = snapshot(2)
    broken.metrics[0].divide_by = "absent"
    artifacts.put_json(candidate.snapshot_key, broken.model_dump_json())
    before = dict(artifacts._items)
    with pytest.raises(KnowledgeIntegrityError) as invalid:
        promote_version(artifacts, knowledge, "p", 2, by="owner", reason="test", force=True)
    assert invalid.value.detail["code"] == "knowledge.missing_denominator"
    assert knowledge.pointer("p") == first.version
    assert artifacts._items == before
    with pytest.raises(KnowledgeIntegrityError):
        publish_version(
            artifacts,
            knowledge,
            broken.model_copy(update={"version": 3}),
            origin="translate:ja",
            applied="automatic",
            replaces=1,
        )
    assert knowledge.get("p", 3) is None and artifacts._items == before


def test_promoting_old_derived_defects_makes_a_new_version_without_rewriting_old_files():
    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    first = publish_version(
        artifacts, knowledge, snapshot(), origin="test", applied="approved", replaces=None
    )
    old = stale(load_snapshot(artifacts, first))
    artifacts.put_json(first.snapshot_key, old.model_dump_json())
    original = artifacts.get_json(first.snapshot_key)
    newer = snapshot(2)
    newer.tables[0].label = "New label"
    publish_version(artifacts, knowledge, newer, origin="change:c", applied="approved", replaces=1)
    restored = promote_version(
        artifacts, knowledge, "p", 1, by="owner", reason="Restore previous definitions"
    )
    assert restored.version == 3 and knowledge.pointer("p") == 3
    assert restored.origin == "restore:1"
    assert restored.decisions[-1].reason == "Restore previous definitions"
    assert restored.decisions[-1].requested_version == 1
    receipt = restored.decisions[-1].reference_normalization
    assert receipt["key"] == restored.reference_normalization_key
    assert receipt["counts"]["removed_definition_pairs"] == 1
    assert json.loads(artifacts.get_json(receipt["key"]))["changed"]
    assert load_snapshot(artifacts, restored).definition_pairs == []
    assert artifacts.get_json(first.snapshot_key) == original


def test_reconciliation_runs_only_after_committed_activation_and_a_noop_can_retry(caplog):
    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    called = []

    def reconcile(before, after):
        assert knowledge.pointer(after.project_id) == after.version
        called.append((before.version if before else None, after.version))

    knowledge.after_activation = reconcile
    publish_version(
        artifacts, knowledge, snapshot(), origin="test", applied="approved", replaces=None
    )
    assert called == [(None, 1)]
    second = snapshot(2)
    second.tables[0].label = "Candidate"
    publish_version(
        artifacts,
        knowledge,
        second,
        origin="test",
        applied="approved",
        replaces=1,
        candidate=True,
    )
    assert called == [(None, 1)]
    promote_version(artifacts, knowledge, "p", 2, by="owner", reason="Reviewed")
    assert called == [(None, 1), (1, 2)]

    def failed(before, after):
        raise RuntimeError("Registry temporarily unavailable")

    knowledge.after_activation = failed
    third = snapshot(3)
    third.tables[0].label = "Third"
    published = publish_version(
        artifacts, knowledge, third, origin="test", applied="approved", replaces=2
    )
    assert published.version == knowledge.pointer("p") == 3
    assert "knowledge.after_activation_failed" in caplog.text
    knowledge.after_activation = reconcile
    retried = publish_version(
        artifacts,
        knowledge,
        third.model_copy(update={"version": 4}),
        origin="test",
        applied="approved",
        replaces=3,
    )
    assert retried.version == 3 and knowledge.get("p", 4) is None
    assert called[-1] == (3, 3)


def test_repeated_preparation_keeps_invalid_nested_records_in_the_publication_archive():
    from core.knowledge.references import normalize_references

    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    original = snapshot()
    metric = original.metrics[0]
    metric.proposed = metric.model_copy(update={"divide_by": "removed-denominator"})
    metric.proposed_by = "older-analysis"
    metric.declined = [
        MetricComputation(
            aggregation="count",
            target_column=None,
            time_column=None,
            divide_by="older-denominator",
        )
    ]
    original.edits = [{"kind": "metric.remove", "metric": "older-denominator"}]
    before = original.model_dump_json()
    prepared = prepare_snapshot(original)
    repeated = prepare_snapshot(prepared.model_copy(update={"version": 1}))
    assert prepared._reference_normalization == repeated._reference_normalization
    assert not normalize_references(repeated)[1].changed
    version = publish_version(
        artifacts, knowledge, repeated, origin="change:c", applied="approved", replaces=None
    )
    archive = json.loads(artifacts.get_json(version.reference_normalization_key))
    assert archive["archived_metric_proposals"][0]["value"]["divide_by"] == "removed-denominator"
    assert archive["archived_metric_proposals"][0]["proposed_by"] == "older-analysis"
    assert archive["archived_declined_definitions"][0]["value"]["divide_by"] == "older-denominator"
    stored = load_snapshot(artifacts, version)
    assert stored.metrics[0].proposed is None and stored.metrics[0].proposed_by is None
    assert stored.metrics[0].declined == []
    assert stored.edits == original.edits
    assert stored._reference_normalization is None
    assert original.model_dump_json() == before
