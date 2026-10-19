from datetime import UTC, datetime

import boto3
import pytest
from botocore.exceptions import ReadTimeoutError
from moto import mock_aws

from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import (
    InMemoryKnowledgeRepository,
    VersionConflict,
    find_version,
    next_version,
    publish_version,
)
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge


def snapshot(version: int, run: str, *terms: TermKnowledge) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p",
        version=version,
        created_at=datetime.now(UTC),
        analysis_runs=[run],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
        terms=list(terms),
    )


def test_a_publish_that_changes_nothing_makes_no_version():
    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()

    def publish(s: KnowledgeSnapshot, replaces: int | None):
        return publish_version(
            artifacts, knowledge, s, origin="x", applied="automatic", replaces=replaces
        )

    first = publish(snapshot(1, "run1"), None)
    # The same knowledge again, even from another run, keeps v1 active.
    assert publish(snapshot(2, "run2"), 1) == first
    assert knowledge.active("p").version == 1
    word = TermKnowledge(
        term="하늘별", meaning="게임", refers=[], source="", added_by="", added_at=datetime.now(UTC)
    )
    changed = publish(snapshot(2, "run2", word), 1)
    assert (changed.version, changed.status) == (2, "candidate")
    assert knowledge.active("p").version == 1


def test_two_publishes_of_one_number_cannot_write_over_each_others_files():
    import pytest

    from application.knowledge.knowledge_store import VersionConflict

    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()

    def publish(s: KnowledgeSnapshot, replaces: int | None):
        return publish_version(
            artifacts, knowledge, s, origin="x", applied="approved", replaces=replaces
        )

    publish(snapshot(1, "run1"), None)
    word = TermKnowledge(
        term="하늘별", meaning="게임", refers=[], source="", added_by="", added_at=datetime.now(UTC)
    )
    other = TermKnowledge(
        term="로드", meaning="게임", refers=[], source="", added_by="", added_at=datetime.now(UTC)
    )
    winner = publish(snapshot(2, "run2", word), 1)
    written = artifacts.get_json(winner.snapshot_key)
    # Another change started from v1 at the same time: it stops before writing a file.
    with pytest.raises(VersionConflict):
        publish(snapshot(2, "run3", other), 1)
    assert artifacts.get_json(winner.snapshot_key) == written
    assert knowledge.active("p").version == 2


def test_a_publish_that_fails_after_claiming_its_number_frees_it():
    import pytest

    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, knowledge, snapshot(1, "run1"), origin="x", applied="automatic", replaces=None
    )
    word = TermKnowledge(
        term="하늘별", meaning="게임", refers=[], source="", added_by="", added_at=datetime.now(UTC)
    )
    real = artifacts.put_json
    artifacts.put_json = lambda key, body: (_ for _ in ()).throw(OSError("S3 down"))
    with pytest.raises(OSError):
        publish_version(
            artifacts, knowledge, snapshot(2, "r", word), origin="x", applied="a", replaces=1
        )
    artifacts.put_json = real
    assert [v.version for v in knowledge.list("p")] == [1]
    again = publish_version(
        artifacts, knowledge, snapshot(2, "r", word), origin="x", applied="a", replaces=1
    )
    assert again.version == 2


def test_fields_this_code_does_not_know_are_kept_when_it_writes_the_knowledge_again():
    import json

    from application.knowledge.knowledge_store import load_snapshot

    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    written = publish_version(
        artifacts, knowledge, snapshot(1, "run1"), origin="x", applied="automatic", replaces=None
    )
    # Written by a newer release: a field of its own at the top, and on a nested model.
    newer = json.loads(artifacts.get_json(written.snapshot_key))
    newer["future_list"] = [{"a": 1}]
    newer["terms"] = [
        {
            "term": "t",
            "meaning": "m",
            "source": "",
            "added_by": "",
            "added_at": "2026-09-27T00:00:00Z",
            "future_flag": True,
        }
    ]
    artifacts.put_json(written.snapshot_key, json.dumps(newer))
    read = load_snapshot(artifacts, written)
    again = json.loads(read.model_dump_json())
    assert again["future_list"] == [{"a": 1}] and again["terms"][0]["future_flag"] is True


def test_knowledge_a_newer_release_wrote_is_not_written_over_by_this_one():
    import pytest

    from application.knowledge.knowledge_store import NewerKnowledge
    from core.knowledge.model import SNAPSHOT_SCHEMA

    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    first = publish_version(
        artifacts, knowledge, snapshot(1, "run1"), origin="x", applied="automatic", replaces=None
    )
    # Unused opt-in features keep the previous reader floor.
    assert first.schema_version == 1
    assert first.schema_version <= SNAPSHOT_SCHEMA
    # A newer release published v2; this one, rolled back to, would drop what it added.
    newer = first.model_copy(update={"version": 2, "schema_version": SNAPSHOT_SCHEMA + 1})
    knowledge.claim(newer)
    knowledge.activate(newer, 1)
    with pytest.raises(NewerKnowledge):
        publish_version(
            artifacts, knowledge, snapshot(3, "run3"), origin="x", applied="automatic", replaces=2
        )
    assert knowledge.active("p").version == 2


TABLE = "knoria-test"


@pytest.fixture
def dynamo(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    for name in ("AWS_PROFILE", "AWS_REGION"):
        monkeypatch.delenv(name, raising=False)
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName=TABLE,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        knowledge = DynamoKnowledgeRepository(TABLE)
        artifacts = InMemoryArtifactStore()
        publish_version(
            artifacts, knowledge, snapshot(1, "r1"), origin="x", applied="a", replaces=None
        )
        yield artifacts, knowledge


def second(artifacts, knowledge):
    word = TermKnowledge(
        term="하늘별", meaning="게임", refers=[], source="", added_by="", added_at=datetime.now(UTC)
    )
    return publish_version(
        artifacts, knowledge, snapshot(2, "r2", word), origin="x", applied="a", replaces=1
    )


def test_an_activation_made_before_its_answer_was_lost_keeps_the_version(dynamo, caplog):
    artifacts, knowledge = dynamo
    real = knowledge.activate

    def made_then_lost(version, replaces):
        real(version, replaces)
        raise ReadTimeoutError(endpoint_url="dynamodb")

    knowledge.activate = made_then_lost
    caplog.set_level("WARNING", logger="application.knowledge.knowledge_store")

    got = second(artifacts, knowledge)

    assert got.version == 2 and knowledge.active("p").version == 2
    assert "knowledge.activate_ambiguous_committed" in caplog.text


def test_a_retry_refused_because_the_first_try_moved_the_pointer_keeps_the_version(dynamo):
    artifacts, knowledge = dynamo
    real = knowledge.activate

    def retried(version, replaces):
        real(version, replaces)  # the first attempt, whose answer was lost
        raise VersionConflict(version.project_id)  # the retry's condition failed

    knowledge.activate = retried

    assert second(artifacts, knowledge).version == 2
    assert knowledge.active("p").version == 2


def test_an_activation_another_publish_won_releases_the_number(dynamo):
    artifacts, knowledge = dynamo
    real = knowledge.activate

    def beaten(version, replaces):
        knowledge._table.update_item(
            Key={"PK": "PROJECT#p", "SK": "KNOWLEDGE#active"},
            UpdateExpression="SET version = :v",
            ExpressionAttributeValues={":v": 3},
        )
        real(version, replaces)

    knowledge.activate = beaten
    with pytest.raises(VersionConflict):
        second(artifacts, knowledge)

    assert [v.version for v in knowledge.list("p")] == [1]


def test_an_activation_whose_pointer_cannot_be_read_again_releases_nothing(dynamo):
    artifacts, knowledge = dynamo

    def lost(version, replaces):
        raise ReadTimeoutError(endpoint_url="dynamodb")

    def unreadable(project_id):
        raise ReadTimeoutError(endpoint_url="dynamodb")

    knowledge.activate, knowledge.pointer = lost, unreadable
    with pytest.raises(ReadTimeoutError):
        second(artifacts, knowledge)

    # Kept: a version nothing points at is harmless; an active one deleted is not.
    assert sorted(v.version for v in knowledge.list("p")) == [1, 2]


def test_a_pointer_naming_a_version_not_kept_is_said_not_read_as_no_knowledge(dynamo, caplog):
    _, knowledge = dynamo
    knowledge._table.delete_item(Key={"PK": "PROJECT#p", "SK": "KNOWLEDGE#v000001"})
    caplog.set_level("ERROR", logger="application.knowledge.knowledge_store")

    assert knowledge.active("p") is None
    assert "knowledge.pointer_dangling" in caplog.text


def test_the_versions_are_read_past_one_page_of_the_table(dynamo):
    """DynamoDB answers a query a page (1 MB) at a time: a project with more versions
    than a page holds still has every one listed, and a new number after all of them."""
    artifacts, knowledge = dynamo
    second(artifacts, knowledge)
    table, query = knowledge._table, knowledge._table.query
    table.query = lambda **asked: query(**(asked | {"Limit": 1}))  # a page holds one item

    assert [v.version for v in knowledge.list("p")] == [1, 2]
    assert next_version(knowledge, "p") == 3


def test_activation_receipts_are_atomic_survive_rollback_and_paginate(dynamo):
    _, knowledge = dynamo
    assert knowledge.activated_versions("p") == {1}
    target = knowledge.get("p", 1).model_copy(update={"version": 2})
    knowledge.claim(target)
    with pytest.raises(VersionConflict):
        knowledge.activate(target, None)
    assert knowledge.activated_versions("p") == {1}
    knowledge.activate(target, 1)
    knowledge.activate(knowledge.get("p", 1), 2)
    # A later metadata update must not erase the activation history.
    knowledge.put_version(target)
    query = knowledge._table.query
    knowledge._table.query = lambda **kwargs: query(**(kwargs | {"Limit": 1}))
    assert knowledge.activated_versions("p") == {1, 2}
    assert knowledge.active("p").version == 1
    assert [v.version for v in knowledge.list("p")] == [1, 2]


def test_lost_activation_response_after_rollback_keeps_the_activated_version(dynamo):
    artifacts, knowledge = dynamo
    activate = knowledge.activate

    def activated_then_rolled_back(version, replaces):
        activate(version, replaces)
        activate(knowledge.get("p", 1), version.version)
        raise ReadTimeoutError(endpoint_url="dynamodb")

    knowledge.activate = activated_then_rolled_back
    with pytest.raises(ReadTimeoutError):
        second(artifacts, knowledge)
    assert knowledge.active("p").version == 1
    assert knowledge.activated_versions("p") == {1, 2}
    assert [v.version for v in knowledge.list("p")] == [1, 2]


@pytest.mark.parametrize("kind", ["memory", "dynamo"])
def test_one_version_is_read_by_its_key_not_by_listing_them_all(kind, request):
    if kind == "dynamo":
        _, knowledge = request.getfixturevalue("dynamo")
    else:
        knowledge = InMemoryKnowledgeRepository()
        publish_version(
            InMemoryArtifactStore(),
            knowledge,
            snapshot(1, "r1"),
            origin="x",
            applied="a",
            replaces=None,
        )
    knowledge.list = lambda *_: pytest.fail("listed every version for one")

    assert find_version(knowledge, "p", 1).version == 1
    assert find_version(knowledge, "p", 7) is None


@pytest.mark.parametrize("kind", ["memory", "dynamo"])
def test_next_number_uses_highest_claim_including_discarded_without_listing(kind, request):
    if kind == "dynamo":
        _, knowledge = request.getfixturevalue("dynamo")
    else:
        knowledge = InMemoryKnowledgeRepository()
        publish_version(
            InMemoryArtifactStore(),
            knowledge,
            snapshot(1, "r"),
            origin="x",
            applied="approved",
            replaces=None,
        )
    first = knowledge.active("p")
    for number, status in [(9, "candidate"), (10, "discarded")]:
        knowledge.claim(first.model_copy(update={"version": number, "status": status}))
    knowledge.list = lambda *_: pytest.fail("Version allocation listed the full history")
    assert next_version(knowledge, "p") == 11
    assert next_version(knowledge, "empty") == 1
    assert knowledge.pointer("p") == 1
    # Allocation is a hint; the claim still arbitrates simultaneous writers.
    claim = first.model_copy(update={"version": 11})
    knowledge.claim(claim)
    with pytest.raises(VersionConflict):
        knowledge.claim(claim)


def test_direct_writers_cannot_publish_a_dangling_relation():
    from core.knowledge.edit import EditError
    from core.knowledge.model import RelationType

    artifacts, repo = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    invalid = snapshot(1, "r").model_copy(
        update={
            "relation_types": [
                RelationType(name="buys", label="buys", domain="customer", range="product"),
            ]
        }
    )
    with pytest.raises(EditError, match="customer"):
        publish_version(
            artifacts,
            repo,
            invalid,
            origin="analysis",
            applied="automatic",
            replaces=None,
        )
    assert repo.list("p") == []
