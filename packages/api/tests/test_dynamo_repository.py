from datetime import UTC, datetime

import boto3
import pytest
from moto import mock_aws

from knoria_api.access import Role
from knoria_api.repository import DynamoProjectRepository, Project

TABLE = "knoria-test"


@pytest.fixture
def repo(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    for name in ("AWS_PROFILE", "AWS_REGION"):
        monkeypatch.delenv(name, raising=False)
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName=TABLE,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK", "GSI1PK", "GSI1SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "GSI1",
                    "KeySchema": [
                        {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                        {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
        )
        yield DynamoProjectRepository(TABLE)


def project(i: int) -> Project:
    now = datetime(2026, 9, 23, tzinfo=UTC)
    return Project(
        id=f"project-{i:03}", name=f"p{i}", description="", created_at=now, updated_at=now
    )


def test_create_get_and_role(repo):
    repo.create(project(1), owner_sub="alice")

    assert repo.get("project-001") == project(1)
    assert repo.role_of("project-001", "alice") is Role.OWNER
    assert repo.role_of("project-001", "bob") is None
    assert repo.get("project-missing") is None


def test_create_does_not_overwrite(repo):
    repo.create(project(1), owner_sub="alice")

    with pytest.raises(repo._client.exceptions.TransactionCanceledException):
        repo.create(project(1), owner_sub="bob")
    assert repo.role_of("project-001", "bob") is None


def test_list_for_returns_only_the_users_projects_beyond_one_batch(repo):
    for i in range(130):  # more than one 100-key BatchGetItem
        repo.create(project(i), owner_sub="alice")
    repo.create(project(999), owner_sub="bob")

    listed = repo.list_for("alice")

    assert len(listed) == 130
    assert {p.id for p, _ in listed} == {f"project-{i:03}" for i in range(130)}
    assert all(role is Role.OWNER for _, role in listed)
    assert [p.id for p, _ in repo.list_for("bob")] == ["project-999"]


def test_added_members_see_the_project_with_their_role(repo):
    repo.create(project(1), owner_sub="alice")
    repo.add_member("project-001", "bob", Role.VIEWER)

    assert repo.role_of("project-001", "bob") is Role.VIEWER
    assert repo.list_for("bob") == [(project(1), Role.VIEWER)]


def test_a_members_scope_is_kept_on_their_membership(repo):
    from knoria_core.query.firewall import EVERYTHING, DataScope

    repo.create(project(1), owner_sub="alice")
    repo.add_member("project-001", "vera", Role.VIEWER)
    assert repo.scope_of("project-001", "vera") == EVERYTHING

    only = DataScope(tables=frozenset({"dw.sales"}), denied_columns=frozenset({"dw.sales.amt"}))
    assert repo.set_scope("project-001", "vera", only)
    assert repo.scope_of("project-001", "vera") == only
    # Every table again, still without the amount.
    wide = DataScope(denied_columns=frozenset({"dw.sales.amt"}))
    assert repo.set_scope("project-001", "vera", wide)
    assert repo.scope_of("project-001", "vera") == wide
    assert not repo.set_scope("project-001", "nobody", only)
    assert repo.role_of("project-001", "nobody") is None
    assert {(m.sub, m.role, m.scope) for m in repo.members("project-001")} == {
        ("alice", Role.OWNER, EVERYTHING),
        ("vera", Role.VIEWER, wide),
    }


def test_rename_keeps_everything_else_and_misses_an_unknown_project(repo):
    repo.create(project(1), "alice")
    later = datetime(2026, 9, 25, tzinfo=UTC)
    renamed = repo.rename("project-001", "새 이름", "설명", later)
    assert (renamed.name, renamed.description, renamed.updated_at) == ("새 이름", "설명", later)
    assert renamed.created_at == project(1).created_at
    assert repo.get("project-001") == renamed
    assert repo.rename("project-missing", "x", "", later) is None


def test_a_knowledge_version_number_is_claimed_once(repo):
    from datetime import UTC, datetime

    from knoria_api.knowledge_store import (
        DynamoKnowledgeRepository,
        KnowledgeVersion,
        VersionConflict,
    )

    knowledge = DynamoKnowledgeRepository(TABLE)
    version = KnowledgeVersion(
        project_id="p",
        version=2,
        created_at=datetime.now(UTC),
        origin="x",
        applied="automatic",
        snapshot_key="s",
        ontology_key="o",
        mapping_key="m",
        tables=0,
        joins=0,
        metrics=0,
        valid_metrics=0,
    )
    knowledge.claim(version)
    with pytest.raises(VersionConflict):
        knowledge.claim(version.model_copy(update={"origin": "another"}))
    assert [v.origin for v in knowledge.list("p")] == ["x"]
    knowledge.release(version)
    knowledge.claim(version.model_copy(update={"origin": "another"}))
    assert [v.origin for v in knowledge.list("p")] == ["another"]
