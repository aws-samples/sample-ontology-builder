from datetime import UTC, datetime

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.repository import DynamoProjectRepository
from application.projects.access import Role
from application.projects.repository import Project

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
    from core.query.firewall import EVERYTHING, DataScope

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


@pytest.mark.parametrize("storage", ["memory", "dynamo"])
def test_a_members_rows_are_kept_audited_and_cleared(repo, storage):
    from application.projects.repository import InMemoryProjectRepository
    from core.query.firewall import EVERYTHING, DataScope
    from core.query.row_scope import RowScope

    projects = InMemoryProjectRepository() if storage == "memory" else repo
    projects.create(project(1), owner_sub="alice")
    projects.add_member("project-001", "vera", Role.VIEWER)
    rows = (
        RowScope(values=frozenset({"3", "4"}), concept="store"),
        RowScope(values=frozenset({"1"}), table="dw.sales", column="staff_id"),
    )
    kept = DataScope(tables=frozenset({"dw.sales"}), rows=rows)
    assert projects.set_scope("project-001", "vera", kept, actor="alice")
    assert projects.scope_of("project-001", "vera") == kept
    assert projects.set_scope("project-001", "vera", EVERYTHING, actor="alice")
    assert projects.scope_of("project-001", "vera") == EVERYTHING
    assert [(c.before, c.after) for c in projects.scope_changes("project-001", "vera")] == [
        (EVERYTHING, kept),
        (kept, EVERYTHING),
    ]


@pytest.mark.parametrize("storage", ["memory", "dynamo"])
def test_scope_decisions_keep_actor_time_and_restorable_before_and_after(repo, storage):
    from application.projects.repository import InMemoryProjectRepository
    from core.query.firewall import EVERYTHING, DataScope

    projects = InMemoryProjectRepository() if storage == "memory" else repo
    projects.create(project(1), owner_sub="alice")
    projects.add_member("project-001", "vera", Role.VIEWER)
    only = DataScope(tables=frozenset({"dw.sales"}), denied_columns=frozenset({"dw.sales.amt"}))
    first, second = datetime(2026, 11, 5, 1, tzinfo=UTC), datetime(2026, 11, 5, 2, tzinfo=UTC)
    assert projects.set_scope("project-001", "vera", only, actor="alice", at=first)
    assert projects.set_scope("project-001", "vera", EVERYTHING, actor="bob", at=second)
    changes = projects.scope_changes("project-001", "vera")
    assert [(c.actor, c.at, c.before, c.after) for c in changes] == [
        ("alice", first, EVERYTHING, only),
        ("bob", second, only, EVERYTHING),
    ]
    assert len({c.id for c in changes}) == 2
    assert projects.scope_changes("project-001", "other") == []
    assert not projects.set_scope("project-001", "nobody", only, actor="alice")
    assert projects.scope_changes("project-001", "nobody") == []


def test_a_rejected_audit_write_cannot_change_the_members_permission(repo, monkeypatch):
    from core.query.firewall import EVERYTHING, DataScope

    repo.create(project(1), owner_sub="alice")
    repo.add_member("project-001", "vera", Role.VIEWER)
    transact = repo._client.transact_write_items

    def reject_audit(**request):
        request["TransactItems"][1]["Put"]["ConditionExpression"] = "attribute_exists(PK)"
        return transact(**request)

    monkeypatch.setattr(repo._client, "transact_write_items", reject_audit)
    with pytest.raises(repo._client.exceptions.TransactionCanceledException):
        repo.set_scope("project-001", "vera", DataScope(tables=frozenset()), actor="alice")
    assert repo.scope_of("project-001", "vera") == EVERYTHING
    assert repo.scope_changes("project-001", "vera") == []


def test_concurrent_scope_changes_retry_with_the_actual_previous_scope(repo, monkeypatch):
    from core.query.firewall import EVERYTHING, DataScope

    repo.create(project(1), owner_sub="alice")
    repo.add_member("project-001", "vera", Role.VIEWER)
    other = DynamoProjectRepository(TABLE)
    only, none = DataScope(tables=frozenset({"dw.sales"})), DataScope(tables=frozenset())
    transact = repo._client.transact_write_items
    raced = False

    def race(**request):
        nonlocal raced
        if not raced:
            raced = True
            assert other.set_scope("project-001", "vera", only, actor="bob")
        return transact(**request)

    monkeypatch.setattr(repo._client, "transact_write_items", race)
    assert repo.set_scope("project-001", "vera", none, actor="alice")
    assert repo.scope_of("project-001", "vera") == none
    changes = repo.scope_changes("project-001", "vera")
    assert [(c.actor, c.before, c.after) for c in changes] == [
        ("bob", EVERYTHING, only),
        ("alice", only, none),
    ]


@pytest.mark.parametrize("storage", ["memory", "dynamo"])
def test_a_missing_membership_never_becomes_an_unrestricted_scope(repo, storage):
    from application.projects.repository import InMemoryProjectRepository
    from application.refusals import Refused
    from core.query.firewall import EVERYTHING, DataScope

    projects = InMemoryProjectRepository() if storage == "memory" else repo
    projects.create(project(1), owner_sub="alice")
    assert projects.scope_of("project-001", "alice") == EVERYTHING
    projects.add_member("project-001", "vera", Role.VIEWER)
    only = DataScope(tables=frozenset({"dw.sales"}))
    projects.set_scope("project-001", "vera", only)
    assert projects.scope_of("project-001", "vera") == only

    with pytest.raises(Refused) as missing:
        projects.scope_of("project-001", "nobody")
    assert missing.value.status_code == 404

    projects.close("project-001")
    for sub in ("alice", "vera"):
        with pytest.raises(Refused) as removed:
            projects.scope_of("project-001", sub)
        assert removed.value.status_code == 404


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

    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.knowledge_store import KnowledgeVersion, VersionConflict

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


def test_a_chat_a_newer_release_wrote_loads_and_is_written_back_whole(repo):
    import json

    from adapters.persistence.chat_store import DynamoChatRepository

    term = {
        "term": "주요 국가",
        "meaning": "한국과 일본",
        "source": "",
        "added_by": "alice",
        "added_at": "2026-09-27T00:00:00Z",
        # Fields of a newer release, on the knowledge a proposal carries.
        "future_flag": True,
    }
    refers = [{"table": "game_dw.sales_txn", "column": "guid", "future_note": "x"}]
    now = "2026-09-27T00:00:00Z"
    newer = {
        "id": "chat-1",
        "project_id": "p",
        "started_by": "alice",
        "started_at": now,
        "updated_at": now,
        "title": "t",
        "messages": [
            {
                "role": "assistant",
                "text": "제안합니다",
                "at": now,
                "proposal": {
                    "summary": "용어",
                    "changes": [
                        {"kind": "term.add", "term": term},
                        {"kind": "term.update", "term": "주요 국가", "refers": refers},
                    ],
                },
            }
        ],
    }
    boto3.resource("dynamodb").Table(TABLE).put_item(
        Item={
            "PK": "PROJECT#p",
            "SK": "CHAT#chat-1",
            "started_by": "alice",
            "chat": json.dumps(newer),
        }
    )
    chats = DynamoChatRepository(TABLE)
    [listed] = chats.list("p", "alice")
    read = chats.get("p", "chat-1")
    assert read == listed
    chats.put(read)
    item = (
        boto3.resource("dynamodb")
        .Table(TABLE)
        .get_item(Key={"PK": "PROJECT#p", "SK": "CHAT#chat-1"})
    )
    [added, updated] = json.loads(item["Item"]["chat"])["messages"][0]["proposal"]["changes"]
    assert added["term"]["future_flag"] is True
    assert updated["refers"][0]["future_note"] == "x"


@pytest.mark.parametrize("others", [1, 120])
def test_a_closed_project_reopens_with_every_member_and_scope_at_once(repo, others):
    from botocore.exceptions import ClientError

    from core.query.firewall import DataScope

    repo.create(project(1), owner_sub="alice")
    for i in range(others):
        repo.add_member("project-001", f"user-{i:03}", Role.VIEWER)
    repo.set_scope("project-001", "user-000", DataScope(tables=frozenset({"d.t"})))
    before = repo.members("project-001")
    with pytest.raises(ClientError):
        # Only a closed project reopens.
        repo.reopen("project-001", before)
    repo.close("project-001")

    repo.reopen("project-001", before)

    assert not repo.closed("project-001")
    assert sorted(repo.members("project-001"), key=lambda m: m.sub) == sorted(
        before, key=lambda m: m.sub
    )
    assert repo.scope_of("project-001", "user-000").tables == frozenset({"d.t"})
    assert [p.id for p, _ in repo.list_for("user-000")] == ["project-001"]


def test_knowledge_languages_are_kept_and_a_project_stored_before_reads_korean(repo):
    made = Project(
        id="project-lang",
        name="l",
        description="",
        created_at=datetime(2026, 10, 1, tzinfo=UTC),
        updated_at=datetime(2026, 10, 1, tzinfo=UTC),
        knowledge_languages=("ko", "en", "ja"),
    )
    repo.create(made, owner_sub="alice")
    assert repo.get("project-lang") == made
    at = datetime(2026, 10, 2, tzinfo=UTC)
    changed = repo.set_languages("project-lang", ("en",), "ko", at)
    assert changed is not None and changed.knowledge_languages == ("en",)
    assert changed.base_language == "ko"
    assert repo.get("project-lang").base_language == "ko"
    # A rename keeps them; a project of no setting (stored before it) is Korean alone.
    renamed = repo.rename("project-lang", "m", "", at)
    assert renamed is not None and renamed.knowledge_languages == ("en",)
    repo._table.update_item(
        Key={"PK": "PROJECT#project-lang", "SK": "META"},
        UpdateExpression="REMOVE knowledge_languages, base_language",
    )
    stored = repo.get("project-lang")
    assert stored.knowledge_languages == ("ko",) and stored.base_language == "ko"
    assert repo.set_languages("project-missing", ("en",), "en", at) is None
    repo.close("project-lang")
    assert repo.set_languages("project-lang", ("en",), "en", at) is None
