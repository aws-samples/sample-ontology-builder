"""Repair previews are exact, non-destructive, and checked again at activation."""

from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import (
    DecisionRefused,
    InMemoryKnowledgeRepository,
    VersionConflict,
    load_snapshot,
    publish_version,
)
from application.knowledge.reference_repair import ReferenceRepairs, preview_snapshot
from core.knowledge.edit import ColumnUpdate, recorded
from core.knowledge.integrity_errors import KnowledgeIntegrityError
from core.knowledge.model import (
    ColumnKnowledge,
    DefinitionPair,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)


@pytest.fixture
def repair():
    service = ReferenceRepairs(InMemoryArtifactStore(), InMemoryKnowledgeRepository())
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="db.items", database="db", name="items", source_id="s",
                columns=[ColumnKnowledge(name="id", type="bigint")],
            )
        ],
        metrics=[
            MetricKnowledge(
                id="items", name="items", table="db.items", label="Items",
                aggregation="count", target_column=None, time_column=None,
            )
        ],
        joins=[], code_domains=[], concepts=[],
    )  # fmt: skip
    snapshot = recorded(
        snapshot, [ColumnUpdate(table="db.items", column="id", label="Person's label")]
    )
    version = publish_version(
        service.artifacts,
        service.knowledge,
        snapshot,
        origin="test",
        applied="approved",
        replaces=None,
    )
    historical = load_snapshot(service.artifacts, version)
    historical.definition_pairs = [
        DefinitionPair(metrics=("items", "removed"), agree=False),
        DefinitionPair(metrics=("removed", "also-removed")),
    ]
    service.artifacts.put_json(version.snapshot_key, historical.model_dump_json())
    return service


def test_preview_is_read_only_and_keeps_person_edits(repair):
    before = dict(repair.artifacts._items)
    report = repair.preview("p")
    assert report.safe
    assert report.definition_pairs_before == 2 and report.definition_pairs_after == 0
    assert report.priority_pairs_before == 1 and report.priority_pairs_after == 0
    assert report.edits == 1 and report.carried.lost_edits == []
    assert before == repair.artifacts._items
    assert repair.knowledge.pointer("p") == 1


def test_prepare_requires_reviewed_basis_and_is_inactive_idempotent(repair):
    preview = repair.preview("p")
    before = dict(repair.artifacts._items)
    with pytest.raises(VersionConflict):
        repair.prepare("p", expected_version=1, expected_digest="not-the-preview")
    assert before == repair.artifacts._items
    _, candidate = repair.prepare("p", expected_version=1, expected_digest=preview.digest)
    _, retried = repair.prepare("p", expected_version=1, expected_digest=preview.digest)
    assert candidate.version == retried.version == 2
    assert repair.knowledge.pointer("p") == 1
    assert repair.artifacts.get_json(repair.knowledge.get("p", 1).snapshot_key) == next(
        body for key, body in before.items() if key.endswith("/snapshot.json")
    )
    after = load_snapshot(repair.artifacts, candidate)
    assert not after.definition_pairs and len(after.edits) == 1


def test_promote_checks_carried_content_and_activates_normal_candidate(repair):
    preview = repair.preview("p")
    _, candidate = repair.prepare("p", expected_version=1, expected_digest=preview.digest)
    promoted = repair.promote("p", candidate.version, by="owner", reason="Reviewed the repair")
    assert repair.knowledge.pointer("p") == promoted.version == 2
    repair.knowledge.source_epoch.advance("p")
    resumed = repair.promote("p", candidate.version, by="owner", reason="Retry follow-up")
    assert resumed.version == promoted.version and len(repair.knowledge.list("p")) == 2
    assert len(load_snapshot(repair.artifacts, promoted).edits) == 1
    assert len(load_snapshot(repair.artifacts, repair.knowledge.get("p", 1)).definition_pairs) == 2


def test_promotion_refuses_a_candidate_with_an_unreviewed_change(repair):
    preview = repair.preview("p")
    _, candidate = repair.prepare("p", expected_version=1, expected_digest=preview.digest)
    changed = load_snapshot(repair.artifacts, candidate)
    changed.metrics[0].label = "Unreviewed"
    repair.artifacts.put_json(candidate.snapshot_key, changed.model_dump_json())
    with pytest.raises(DecisionRefused, match="differs"):
        repair.promote("p", candidate.version, by="owner", reason="test")
    assert repair.knowledge.pointer("p") == 1


def test_promotion_refuses_source_epoch_change(repair):
    preview = repair.preview("p")
    _, candidate = repair.prepare("p", expected_version=1, expected_digest=preview.digest)
    repair.knowledge.source_epoch.advance("p")
    with pytest.raises(VersionConflict):
        repair.promote("p", candidate.version, by="owner", reason="test")
    assert repair.knowledge.pointer("p") == 1


def test_a_missing_archive_blocks_candidate_reuse_and_activation(repair):
    preview = repair.preview("p")
    _, candidate = repair.prepare("p", expected_version=1, expected_digest=preview.digest)
    repair.artifacts.delete(candidate.reference_normalization_key)
    with pytest.raises(DecisionRefused, match="archive cannot be verified"):
        repair.prepare("p", expected_version=1, expected_digest=preview.digest)
    with pytest.raises(DecisionRefused, match="archive cannot be verified"):
        repair.promote("p", candidate.version, by="owner", reason="test")
    assert repair.knowledge.pointer("p") == 1


def test_promotion_cannot_drop_a_person_edit_published_since_preview(repair):
    preview = repair.preview("p")
    _, candidate = repair.prepare("p", expected_version=1, expected_digest=preview.digest)
    newer = load_snapshot(repair.artifacts, repair.knowledge.active("p"))
    newer = recorded(
        newer.model_copy(update={"version": 3}),
        [ColumnUpdate(table="db.items", column="id", label="Newer person's label")],
    )
    publish_version(
        repair.artifacts,
        repair.knowledge,
        newer,
        origin="change:person",
        applied="approved",
        replaces=1,
    )
    with pytest.raises(VersionConflict):
        repair.promote("p", candidate.version, by="owner", reason="test")
    assert repair.knowledge.pointer("p") == 3
    assert (
        load_snapshot(repair.artifacts, repair.knowledge.active("p")).tables[0].columns[0].label
        == "Newer person's label"
    )


def test_preview_cannot_repair_executable_references(repair):
    version = repair.knowledge.active("p")
    broken = load_snapshot(repair.artifacts, version)
    broken.metrics[0].divide_by = "missing-denominator"
    with pytest.raises(KnowledgeIntegrityError):
        preview_snapshot(broken)
