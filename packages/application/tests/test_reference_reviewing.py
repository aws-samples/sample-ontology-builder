from datetime import UTC, datetime

import pytest

from application.knowledge.identifier_manifest import migrated, plan
from application.knowledge.identifier_source import registered_source
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.reference_reviewing import (
    cases_for_review,
    validate_review,
    with_reviews,
)
from core.knowledge.concepts import derive_concepts
from core.knowledge.merge import replace_source
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
)
from core.knowledge.reference_reviews import ReferenceReview
from core.query.firewall import DataScope, visible


@pytest.fixture
def ambiguous():
    parents = [
        TableKnowledge(
            id=f"db.{name}",
            source_id="s",
            database="db",
            name=name,
            columns=[ColumnKnowledge(name="id", type="string")],
            key_columns=["id"],
            key_verified=True,
        )
        for name in ("a", "b")
    ]
    child = TableKnowledge(
        id="db.children",
        source_id="s",
        database="db",
        name="children",
        columns=[ColumnKnowledge(name="parent_id", type="string")],
    )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 10, 15, tzinfo=UTC),
        tables=[*parents, child],
        analysis_runs=[],
        code_domains=[],
        metrics=[],
        concepts=[
            Concept(name="parent", label="Parent", identifiers=[f"{p.id}.id" for p in parents])
        ],
        joins=[
            JoinKnowledge(
                id=f"children-{p.name}",
                child_table=child.id,
                parent_table=p.id,
                pairs=[("parent_id", "id")],
                cardinality="N:1",
                inner_safe=True,
                parent_unique=True,
                coverage=1,
            )
            for p in parents
        ],
    )
    registry = InMemoryIdentifierRepository()
    manifest = plan(snapshot, registry, 0)
    return snapshot, registry, migrated(snapshot, manifest)


def decision(snapshot, outcome="unlinked"):
    [case] = cases_for_review(snapshot)
    return ReferenceReview(
        concept=case.concept,
        table=case.table,
        source_id=case.source_id,
        columns=case.choices[0].reference_columns,
        basis=case.basis,
        outcome=outcome,
        scope=case.choices[0].scope if outcome == "linked" else "",
        by="reviewer",
        reason="Reviewed the issuer evidence",
        at=datetime.now(UTC),
    )


def test_unlinked_decision_is_remembered_by_next_migration_and_reanalysis(ambiguous):
    before, registry, scoped = ambiguous
    review = decision(scoped)
    validate_review(scoped, review)
    stored = registry.save_reference_review("p", review, 0)
    manifest = plan(before, registry, registry.source_epoch.read("p"))
    assert not any(n.kind == "unresolved_reference_scope" for n in manifest.notices)
    assert any(
        n.kind == "reviewed_reference_scope" and n.severity == "information"
        for n in manifest.notices
    )
    active = migrated(before, manifest)
    assert active.reference_reviews == [stored.review]
    assert "검토 후" in " ".join(active.concepts[0].problems)
    assert not next(b for b in active.concepts[0].bindings if not b.identity).aligned
    assert plan(before, registry, registry.source_epoch.read("p")).id == manifest.id

    fresh = before.model_copy(deep=True)
    fresh.tables[0].label = "Edited label"
    fresh.joins[0].coverage = 0.95
    fresh.joins[0].id = "another-name-for-the-same-key"
    fresh, held = registered_source(active, fresh, "s", "Source", registry, frozenset())
    merged = derive_concepts(replace_source(active, fresh, "s", held))
    assert merged.reference_reviews == active.reference_reviews
    [case] = merged._reference_cases
    assert case.accepts(stored.review)
    assert "검토 후" in " ".join(merged.concepts[0].problems)


def test_new_target_reopens_the_case_without_erasing_the_old_decision(ambiguous):
    _, registry, scoped = ambiguous
    saved = registry.save_reference_review("p", decision(scoped), 0)
    reviewed = with_reviews(scoped, [saved.review])
    other = reviewed.tables[0].model_copy(update={"id": "table_" + "f" * 32, "name": "new_issuer"})
    reviewed.tables.append(other)
    reviewed.concepts[0].identifiers.append(f"{other.id}.id")
    reviewed.joins.append(
        reviewed.joins[0].model_copy(update={"id": "new-target", "parent_table": other.id})
    )
    changed = derive_concepts(reviewed)
    [case] = changed._reference_cases
    assert not case.accepts(saved.review)
    assert "검토 후" not in " ".join(changed.concepts[0].problems)
    assert changed.reference_reviews == [saved.review]
    with pytest.raises(ValueError, match="changed"):
        validate_review(changed, saved.review)


def test_link_then_unlink_survives_source_merge_and_does_not_merge_parent_identities(ambiguous):
    before, registry, scoped = ambiguous
    linked = registry.save_reference_review("p", decision(scoped, "linked"), 0)
    manifest = plan(before, registry, registry.source_epoch.read("p"))
    active = migrated(before, manifest)
    reference = next(b for b in active.concepts[0].bindings if not b.identity)
    assert reference.aligned and reference.identity_scope == linked.review.scope
    assert len({b.identity_scope for b in active.concepts[0].bindings if b.identity}) == 2
    unlinked = decision(active)
    validate_review(active, unlinked)
    saved = registry.save_reference_review("p", unlinked, 1)
    fresh, held = registered_source(active, before, "s", "Source", registry, frozenset())
    after = derive_concepts(replace_source(active, fresh, "s", held))
    reference = next(b for b in after.concepts[0].bindings if not b.identity)
    assert not reference.aligned
    assert after.reference_reviews == [saved.review]
    assert not after.identity_scopes


def test_review_belongs_to_its_source_and_is_hidden_from_partial_readers(ambiguous):
    _, _, scoped = ambiguous
    review = decision(scoped)
    with pytest.raises(ValueError):
        validate_review(scoped, review.model_copy(update={"source_id": "other"}))
    reviewed = with_reviews(scoped, [review])
    shown = visible(reviewed, DataScope(tables=frozenset({review.table})))
    assert shown.reference_reviews == []


def test_same_options_in_a_different_order_keep_the_review_basis(ambiguous):
    _, _, scoped = ambiguous
    review = decision(scoped)
    scoped.joins.reverse()
    assert cases_for_review(scoped)[0].accepts(review)
