"""A change set is decided by one request at a time, in the table too (moto): a second
claim is refused, a decided change cannot be claimed, a claim left by a request that died
is taken again after it holds, and writing the decision lets the claim go."""

from datetime import UTC, datetime, timedelta

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.change_store import DynamoChangeRepository
from application.knowledge import change_store
from application.knowledge.change_store import ChangeBusy, ChangeSet

TABLE = "knoria-test"


def test_unprocessed_rejection_reads_never_mean_no_previous_rejection(changes, monkeypatch):
    import adapters.persistence.change_store as module
    from application.knowledge.change_store import ReviewUnavailable

    calls = []

    def unprocessed(**kwargs):
        calls.append(kwargs)
        return {"Responses": {}, "UnprocessedKeys": kwargs["RequestItems"]}

    monkeypatch.setattr(changes._dynamo, "batch_get_item", unprocessed)
    monkeypatch.setattr(module.time, "sleep", lambda _: None)
    with pytest.raises(ReviewUnavailable):
        changes.rejected("p", "document:d", ["a" * 64])
    assert len(calls) == 8


def test_unprocessed_change_reads_never_mean_no_pending_combination(changes, monkeypatch):
    import adapters.persistence.change_store as module
    from application.knowledge.change_store import ReviewUnavailable

    monkeypatch.setattr(
        changes._dynamo,
        "batch_get_item",
        lambda **args: {"Responses": {}, "UnprocessedKeys": args["RequestItems"]},
    )
    monkeypatch.setattr(module.time, "sleep", lambda _: None)
    with pytest.raises(ReviewUnavailable):
        changes.get_many("p", ["change-1"])


def test_batch_change_reads_are_scoped_and_retry_unprocessed_keys(changes, monkeypatch):
    read = changes._dynamo.batch_get_item
    calls = []

    def initially_unprocessed(**args):
        calls.append(args)
        if len(calls) == 1:
            return {"Responses": {}, "UnprocessedKeys": args["RequestItems"]}
        return read(**args)

    monkeypatch.setattr(changes._dynamo, "batch_get_item", initially_unprocessed)
    assert list(changes.get_many("p", ["change-1", "change-1", "missing"])) == ["change-1"]
    assert len(calls) == 2
    assert changes.get_many("another-project", ["change-1"]) == {}


def test_cleanup_of_a_failed_request_does_not_release_a_new_owners_claim(changes, monkeypatch):
    first = changes.claim("p", "change-1")
    monkeypatch.setattr(change_store, "CLAIM_HOLDS", timedelta(0))
    second = changes.claim("p", "change-1")
    monkeypatch.setattr(change_store, "CLAIM_HOLDS", timedelta(minutes=5))
    changes.release("p", "change-1", first)
    with pytest.raises(ChangeBusy):
        changes.claim("p", "change-1")
    changes.put(change("discarded"), second)


@pytest.fixture
def changes(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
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
        repo = DynamoChangeRepository(TABLE)
        repo.put(change())
        yield repo


def change(status="pending") -> ChangeSet:
    return ChangeSet(
        id="change-1",
        project_id="p",
        title="t",
        changes=[],
        status=status,
        author="alice",
        created_at=datetime(2026, 9, 30, tzinfo=UTC),
        base_version=1,
    )


def test_a_change_claimed_is_claimed_by_no_other_until_it_is_decided(changes):
    token = changes.claim("p", "change-1")
    with pytest.raises(ChangeBusy):
        changes.claim("p", "change-1")

    changes.put(change("applied"), token)

    assert changes.get("p", "change-1").status == "applied"
    with pytest.raises(ChangeBusy):  # decided: nothing left to claim
        changes.claim("p", "change-1")


def test_a_decision_whose_claim_was_taken_over_is_not_written(changes, monkeypatch):
    first = changes.claim("p", "change-1")
    monkeypatch.setattr(change_store, "CLAIM_HOLDS", timedelta(0))  # the first one died
    changes.claim("p", "change-1")

    with pytest.raises(ChangeBusy):
        changes.put(change("discarded"), first)
    assert changes.get("p", "change-1").status == "pending"


def test_a_claim_let_go_after_a_decision_failed_can_be_taken_again(changes):
    token = changes.claim("p", "change-1")
    changes.release("p", "change-1", token)
    changes.put(change("applied"), changes.claim("p", "change-1"))
    assert changes.get("p", "change-1").status == "applied"


def test_a_change_written_before_its_status_was_beside_it_is_claimed_when_it_says_pending(
    changes,
):
    boto3.resource("dynamodb").Table(TABLE).update_item(
        Key={"PK": "PROJECT#p", "SK": "CHANGE#change-1"},
        UpdateExpression="REMOVE #s",
        ExpressionAttributeNames={"#s": "status"},
    )
    assert changes.claim("p", "change-1")


def test_a_change_written_before_its_status_was_beside_it_is_claimed_only_if_it_says_pending(
    changes,
):
    """A release before this (or one rolled back to) writes the record alone: its body
    says what became of it, and a discarded one is never taken as pending."""
    table = boto3.resource("dynamodb").Table(TABLE)
    table.put_item(  # as that release writes it
        Item={
            "PK": "PROJECT#p",
            "SK": "CHANGE#change-1",
            "change": change("discarded").model_dump_json(),
        }
    )
    with pytest.raises(ChangeBusy):
        changes.claim("p", "change-1")


def test_a_claim_holds_longer_than_any_request_that_decides_can_live():
    from application.analysis.deadlines import API_TIMEOUT_SECONDS
    from application.knowledge.change_store import CLAIM_HOLDS

    assert timedelta(seconds=2 * API_TIMEOUT_SECONDS) <= CLAIM_HOLDS


def test_a_record_s_body_says_its_status_once_so_a_legacy_read_of_it_is_its_own():
    """The legacy conditions match `"status":"<s>"` in the stored body (claim, and a
    document's start): only right while the record holds status at its top alone. A
    nested model or field named so would fail this before it made those conditions lie."""
    from core.documents.model import Document

    for model in (ChangeSet, Document):
        schema = model.model_json_schema()
        named = [schema.get("properties", {})] + [
            d.get("properties", {}) for d in schema.get("$defs", {}).values()
        ]
        assert sum("status" in properties for properties in named) == 1, model.__name__
