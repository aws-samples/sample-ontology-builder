from datetime import UTC, datetime, timedelta

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.identifier_store import DynamoIdentifierRepository
from application.knowledge import identifier_store
from application.knowledge.identifier_store import (
    IdentifierConflict,
    InMemoryIdentifierRepository,
    MigrationRun,
)


@pytest.fixture(params=["memory", "dynamo"])
def store(request, monkeypatch):
    if request.param == "memory":
        yield InMemoryIdentifierRepository()
        return
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="identifiers",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": name, "AttributeType": "S"} for name in ("PK", "SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield DynamoIdentifierRepository("identifiers")


def test_identical_physical_names_in_independent_sources_never_share_identity(store):
    crm = store.table("p", "crm", "public", "users")
    assert store.table("p", "crm", "public", "users") == crm
    assert store.table("p", "erp", "public", "users").id != crm.id
    assert store.table("other", "crm", "public", "users").id != crm.id
    old = store.member("p", "crm", "metric", "count", existing_id="public.users.count")
    assert store.member("p", "crm", "metric", "count") == old
    with pytest.raises(IdentifierConflict):
        store.member("p", "erp", "metric", "count", existing_id=old.id)
    assert store.member("p", "erp", "metric", "count").id != old.id


def test_reference_review_cas_keeps_history_and_advances_source_epoch_atomically(store):
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from core.knowledge.reference_reviews import ReferenceReview

    review = ReferenceReview(
        concept="customer",
        table="table_" + "a" * 32,
        source_id="s",
        columns=["id"],
        basis="b" * 64,
        outcome="unlinked",
        by="owner",
        reason="No unique authoritative target",
        at=datetime.now(UTC),
    )
    first = store.save_reference_review("p", review, 0)
    assert first.revision == first.review.revision == 1
    with pytest.raises(IdentifierConflict):
        store.save_reference_review("p", review.model_copy(update={"reason": "stale"}), 0)
    assert store.reference_reviews("p") == [first]
    assert store.reference_reviews("other") == []
    second = store.save_reference_review("p", review.model_copy(update={"reason": "Rechecked"}), 1)
    assert second.revision == 2 and store.reference_reviews("p") == [second]
    if isinstance(store, InMemoryIdentifierRepository):
        assert store.source_epoch.read("p") == 2
        assert store.reference_review_history == [first, second]
    else:
        assert DynamoKnowledgeRepository("identifiers").source_revision("p") == 2
        assert (
            store._get("p", f"REFERENCE_REVIEW_EVENT#{review.key}#000001")["body"]
            == first.model_dump_json()
        )
        assert (
            store._get("p", f"REFERENCE_REVIEW_EVENT#{review.key}#000002")["body"]
            == second.model_dump_json()
        )


def test_renaming_retains_id_and_retires_the_old_location(store):
    before = store.table("p", "crm", "public", "users")
    changed = store.rename(before, "public", "customers")
    assert changed.id == before.id and changed.revision == before.revision + 1
    assert store.table("p", "crm", "public", "customers") == changed
    with pytest.raises(IdentifierConflict):
        store.table("p", "crm", "public", "users")
    with pytest.raises(IdentifierConflict):
        store.rename(before, "public", "someone_else")


def test_manifest_may_not_silently_change_its_preallocated_id(store):
    before = store.table("p", "s", "db", "users")
    with pytest.raises(IdentifierConflict):
        store.table("p", "s", "db", "users", proposed_id="table_" + "0" * 32)
    assert store.table("p", "s", "db", "users") == before


def test_migration_lease_release_is_owned_and_cas_protects_its_journal(store, monkeypatch):
    run = store.start_migration(
        MigrationRun(
            id="m",
            project_id="p",
            manifest_key="manifest",
            base_version=1,
            source_revision=0,
            created_by="owner",
            created_at=datetime.now(UTC),
        )
    )
    first = store.claim_migration("p", "m")
    with pytest.raises(IdentifierConflict):
        store.claim_migration("p", "m")
    monkeypatch.setattr(identifier_store, "MIGRATION_LEASE", timedelta(0))
    second = store.claim_migration("p", "m")
    monkeypatch.setattr(identifier_store, "MIGRATION_LEASE", timedelta(minutes=5))
    store.release_migration("p", "m", first)
    with pytest.raises(IdentifierConflict):
        store.claim_migration("p", "m")
    with pytest.raises(IdentifierConflict):
        store.save_migration(run, first)
    saved = store.save_migration(run.model_copy(update={"candidate_version": 2}), second)
    assert saved.revision == 2
    with pytest.raises(IdentifierConflict):
        store.save_migration(run, second)
    store.release_migration("p", "m", second)
    assert store.claim_migration("p", "m")
    assert store.migration("other", "m") is None
