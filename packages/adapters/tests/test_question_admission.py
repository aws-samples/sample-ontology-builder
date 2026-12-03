"""The intake ceiling is shared, conditional and held until a whole question ends."""

import threading
from datetime import UTC, datetime, timedelta

import boto3
import pytest
from botocore.client import BaseClient
from moto import mock_aws

from adapters.persistence.artifacts import S3ArtifactStore
from adapters.persistence.question_store import DynamoQuestionRepository
from application.analysis.deadlines import QUESTION_DEADLINE
from application.questions.admission import INTAKE_HOLD
from application.questions.question_store import InMemoryQuestionRepository, Question, claim
from application.refusals import Refused


@pytest.fixture(params=["memory", "dynamo"])
def stores(request, monkeypatch):
    if request.param == "memory":
        store = InMemoryQuestionRepository()
        yield store, lambda: store
        return
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="admission",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in ("PK", "SK")],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        boto3.client("s3").create_bucket(
            Bucket="admission-artifacts",
            CreateBucketConfiguration={"LocationConstraint": "ap-northeast-2"},
        )

        def another():
            return DynamoQuestionRepository("admission", S3ArtifactStore("admission-artifacts"))

        yield another(), another


def question(name, user="alice", project="p", **fields):
    return Question(
        id=name,
        project_id=project,
        asked_by=user,
        asked_at=datetime.now(UTC),
        question="Amount?",
        status="running",
    ).model_copy(update=fields)


def accept(store, item):
    store.reserve(item)
    store.put(item)
    return item


def test_slots_are_per_user_across_projects_and_store_instances(stores):
    store, another = stores
    accept(store, question("one", project="a"))
    accept(another(), question("two", project="b"))
    with pytest.raises(Refused) as full:
        accept(another(), question("three", project="c"))
    assert full.value.status_code == 429
    assert store.get("c", "three") is None
    accept(another(), question("bob-one", user="bob"))
    accept(another(), question("bob-two", user="bob"))


def test_simultaneous_admissions_cannot_overbook(stores, monkeypatch):
    store, _ = stores
    if isinstance(store, DynamoQuestionRepository):
        # moto does not isolate concurrent conditional writes as DynamoDB does: each write
        # is taken one at a time, every admission still reads the book before any writes.
        one_at_a_time = threading.Lock()
        call = BaseClient._make_api_call

        def isolated(client, operation, params):
            if operation in {"PutItem", "UpdateItem", "DeleteItem", "TransactWriteItems"}:
                with one_at_a_time:
                    return call(client, operation, params)
            return call(client, operation, params)

        monkeypatch.setattr(BaseClient, "_make_api_call", isolated)
    barrier = threading.Barrier(6)
    waited = threading.local()
    get = store._admission.books.get

    def simultaneous(user):
        previous = get(user)
        if not getattr(waited, "once", False):
            waited.once = True
            barrier.wait(10)
        return previous

    monkeypatch.setattr(store._admission.books, "get", simultaneous)
    results, errors = [], []

    def submit(index):
        try:
            accept(store, question(f"q-{index}"))
            results.append("accepted")
        except Refused as error:
            results.append(error.status_code)
        except Exception as error:
            errors.append(error)

    workers = [threading.Thread(target=submit, args=(i,)) for i in range(6)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(20)
    assert not errors and all(not worker.is_alive() for worker in workers)
    assert results.count("accepted") == 2 and results.count(429) == 4
    assert len(store.list("p", 20)) == 2


@pytest.mark.parametrize("status", ["answered", "failed", "cancelled", "needs_clarification"])
def test_finished_questions_return_a_slot(stores, status):
    store, _ = stores
    first = accept(store, question("one"))
    accept(store, question("two"))
    store.put(first.model_copy(update={"status": status}))
    accept(store, question("three"))


def test_cancel_request_alone_does_not_return_a_slot(stores):
    store, _ = stores
    first = accept(store, question("one"))
    accept(store, question("two"))
    store.put(first.model_copy(update={"cancel_requested": True}))
    with pytest.raises(Refused):
        accept(store, question("three"))


def test_a_split_holds_its_slot_while_any_part_is_running(stores):
    store, _ = stores
    parent = accept(store, question("one"))
    accept(store, question("two"))
    left = question("left", parent_id=parent.id)
    right = question("right", parent_id=parent.id)
    store.put(left)
    store.put(right)
    store.put(parent.model_copy(update={"status": "split", "parts": [left.id, right.id]}))
    store.put(left.model_copy(update={"status": "answered"}))
    with pytest.raises(Refused):
        accept(store, question("three"))
    store.put(right.model_copy(update={"status": "failed"}))
    accept(store, question("four"))


def test_a_dead_intake_is_reclaimed_and_cannot_later_write_its_question(stores):
    store, _ = stores
    now = datetime.now(UTC)
    store._admission.clock = lambda: now
    delayed = question("delayed")
    store.reserve(delayed)
    accept(store, question("second"))
    store._admission.clock = lambda: now + INTAKE_HOLD + timedelta(seconds=1)
    accept(store, question("replacement"))
    with pytest.raises(Refused) as expired:
        store.put(delayed)
    assert expired.value.status_code == 429 and store.get("p", delayed.id) is None


def test_a_question_written_after_a_missing_read_keeps_its_reserved_slot(stores, monkeypatch):
    store, _ = stores
    arriving = question("arriving")
    store.reserve(arriving)
    accept(store, question("second"))
    get = store.get
    written = []

    def arrives(project, question_id):
        found = get(project, question_id)
        if question_id == arriving.id and not written:
            written.append(True)
            store.put(arriving)
        return found

    monkeypatch.setattr(store, "get", arrives)
    with pytest.raises(Refused):
        accept(store, question("third"))
    assert get("p", arriving.id).status == "running"


def test_a_late_intake_confirmed_before_reclamation_invalidates_the_stale_count(
    stores, monkeypatch
):
    store, _ = stores
    now = datetime.now(UTC)
    store._admission.clock = lambda: now
    delayed = question("delayed")
    store.reserve(delayed)
    accept(store, question("second"))
    store._admission.clock = lambda: now + INTAKE_HOLD + timedelta(seconds=1)
    replace = store._admission.books.replace
    confirmed = []

    def confirm_first(user, previous, slots):
        if not confirmed:
            confirmed.append(True)
            store.put(delayed)
        return replace(user, previous, slots)

    monkeypatch.setattr(store._admission.books, "replace", confirm_first)
    with pytest.raises(Refused):
        accept(store, question("third"))
    assert store.get("p", delayed.id).status == "running"
    assert store.get("p", "third") is None


def test_a_dead_worker_is_settled_before_its_slot_is_reclaimed(stores):
    store, _ = stores
    old = accept(store, question("old"))
    accept(store, question("two"))
    now = datetime.now(UTC)
    store.put(old.model_copy(update={"asked_at": now - QUESTION_DEADLINE - timedelta(seconds=1)}))
    accept(store, question("three"))
    assert store.get("p", old.id).status == "failed"
    assert claim(store, "p", old.id, QUESTION_DEADLINE) is None


def test_expiry_cannot_drop_a_worker_that_claimed_the_question_in_between(stores, monkeypatch):
    store, _ = stores
    old = accept(store, question("old"))
    accept(store, question("two"))
    now = datetime.now(UTC)
    store.put(old.model_copy(update={"asked_at": now - QUESTION_DEADLINE - timedelta(seconds=1)}))
    put = store.put
    claimed = []

    def race(item):
        if item.id == old.id and item.status == "failed" and not claimed:
            claimed.append(claim(store, "p", old.id, QUESTION_DEADLINE))
        put(item)

    monkeypatch.setattr(store, "put", race)
    with pytest.raises(Refused):
        accept(store, question("three"))
    assert claimed[0] is not None
    assert store.get("p", old.id).status == "running"


def test_an_operator_sets_how_many_questions_one_person_may_run_at_once(monkeypatch):
    from application.settings import Settings

    assert Settings(auth_mode="dev").max_running_questions == 2
    monkeypatch.setenv("KNORIA_MAX_RUNNING_QUESTIONS", "5")
    assert Settings(auth_mode="dev").max_running_questions == 5
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="wider",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in ("PK", "SK")],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        boto3.client("s3").create_bucket(
            Bucket="wider-artifacts",
            CreateBucketConfiguration={"LocationConstraint": "ap-northeast-2"},
        )
        store = DynamoQuestionRepository("wider", S3ArtifactStore("wider-artifacts"), max_running=3)
        for name in ("a", "b", "c"):
            accept(store, question(name, project=f"p{name}"))
        with pytest.raises(Refused):
            accept(store, question("d", project="pd"))


def test_a_book_held_by_a_confirming_transaction_is_read_again_not_failed(monkeypatch):
    from botocore.exceptions import ClientError

    from adapters.persistence.question_admission import DynamoBookStore
    from application.questions.admission import Book

    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        books = DynamoBookStore("any")

        def held(**_):
            raise ClientError(
                {"Error": {"Code": "TransactionConflictException", "Message": "held"}}, "PutItem"
            )

        monkeypatch.setattr(books._table, "put_item", held)
        assert books.replace("alice", Book(), []) is False
