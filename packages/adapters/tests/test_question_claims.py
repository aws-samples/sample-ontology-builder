"""A question is answered by one run however often it is delivered, in memory and in the
table (moto). Before, a delivery read the question running and wrote its start over it;
a second delivery while the first ran did the same, and both ran the model and the
queries. Now a run claims the question (question_store.claim): written over the rev it
read, with a lease of its own; a second delivery, read at the same rev or after, finds
it held and runs nothing. A lease past its time (its run died) is claimed again, and the
run that held it writes nothing more."""

import json
import threading
from datetime import UTC, datetime, timedelta

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.artifacts import S3ArtifactStore
from adapters.persistence.question_store import (
    DynamoConversationRepository,
    DynamoQuestionRepository,
)
from application.questions import question_runner
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import (
    Conversation,
    InMemoryConversationRepository,
    InMemoryQuestionRepository,
    LeaseLost,
    Question,
    RunLease,
    claim,
)
from core.query.answer import Answer

TABLE = "knoria-claims"
BUCKET = "knoria-claims-artifacts"
ASKED = datetime.now(UTC)  # within its deadline


@pytest.fixture(params=["memory", "dynamo"])
def questions(request, monkeypatch):
    conversation = Conversation(
        id="c",
        project_id="p",
        title="t",
        created_by="alice",
        created_at=ASKED,
        updated_at=ASKED,
    )
    if request.param == "memory":
        InMemoryConversationRepository().put(conversation)
        yield InMemoryQuestionRepository()
        return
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
        boto3.client("s3").create_bucket(
            Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "ap-northeast-2"}
        )
        DynamoConversationRepository(TABLE).put(conversation)
        yield DynamoQuestionRepository(TABLE, S3ArtifactStore(BUCKET))


def asked(questions, **fields) -> None:
    questions.put(
        Question(
            id="question-1",
            project_id="p",
            conversation_id="c",
            question="매출",
            asked_by="alice",
            asked_at=ASKED,
            status="running",
            **fields,
        )
    )


def runner_over(questions, answering) -> QuestionRunner:
    """A runner whose answer is `answering` (what a run's model calls and queries are)."""
    runner = QuestionRunner(
        questions,
        knowledge=None,  # type: ignore[arg-type]
        artifacts=None,  # type: ignore[arg-type]
        sources=None,  # type: ignore[arg-type]
        model_id="m",
        model_client=lambda: None,
        query_factory=None,  # type: ignore[arg-type]
    )
    runner._answer = answering  # type: ignore[method-assign]
    return runner


def answered(text: str) -> dict:
    found = Answer(
        question="매출", status="answered", sql="SELECT 1", message=text, knowledge_version=1
    )
    return {"status": "answered", "answer": found, "error": ""}


EVENT = {"project_id": "p", "question_id": "question-1"}


def test_two_deliveries_at_once_are_one_run(questions, monkeypatch):
    """Both deliveries read the question running, unclaimed, before either writes: one
    claim is written, the other is refused by the rev, reads again and finds it held."""
    asked(questions)
    runs: list[str] = []
    both_read = threading.Barrier(2)
    waited = threading.local()
    put = questions.put
    # DynamoDB checks a write's condition and writes it as one step; moto checks and
    # stores in the caller's thread, so two threads can both pass the check before either
    # stores (under load: a CI runner). The writes are made one at a time, as the table
    # makes them; that the second is refused by the rev is what is tested.
    one_at_a_time = threading.Lock()

    def put_after_both_read(question):
        if not getattr(waited, "once", False):  # each delivery's first write: its claim
            waited.once = True
            both_read.wait(10)
        with one_at_a_time:
            put(question)

    monkeypatch.setattr(questions, "put", put_after_both_read)
    said: list[dict] = []
    returned = threading.Event()

    def answering(question, scope, watch=None, spent=None, billed=None):
        runs.append(question.lease.token)
        returned.wait(10)  # still answering when the other delivery returns
        return answered("a")

    def deliver():
        said.append(runner.run(EVENT))
        returned.set()

    runner = runner_over(questions, answering)
    deliveries = [threading.Thread(target=deliver) for _ in range(2)]
    for d in deliveries:
        d.start()
    for d in deliveries:
        d.join(30)

    assert len(runs) == 1  # one model call, one query: one run
    assert sorted(s["status"] for s in said) == ["answered", "held"]
    kept = questions.get("p", "question-1")
    assert kept.status == "answered" and kept.lease is None  # let go with the answer


def test_a_delivery_while_its_run_answers_runs_nothing(questions):
    """As it was reproduced: delivered again while the first run is in its model call."""
    asked(questions)
    runs: list[str] = []
    again: list[dict] = []

    def answering(question, scope, watch=None, spent=None, billed=None):
        runs.append(question.lease.token)
        again.append(runner.run(EVENT))  # Lambda delivers the async invoke once more
        return answered("a")

    runner = runner_over(questions, answering)

    assert runner.run(EVENT) == {"status": "answered"}
    assert len(runs) == 1 and again == [{"status": "held"}]
    assert runner.run(EVENT) == {"status": "answered"}  # after it ended: answered once
    assert len(runs) == 1


def test_a_lease_past_its_time_is_claimed_again_by_the_next_delivery(questions):
    """The run that claimed it died (its lease is past): a delivery answers it."""
    dead = RunLease(token="dead", until=datetime.now(UTC) - timedelta(seconds=1))
    asked(questions, lease=dead, started_at=ASKED)
    runs: list[str] = []
    runner = runner_over(
        questions,
        lambda q, scope, watch=None, spent=None, billed=None: (
            runs.append(q.lease.token) or answered("a")
        ),
    )

    assert runner.run(EVENT) == {"status": "answered"}
    assert len(runs) == 1 and runs[0] != "dead"
    assert questions.get("p", "question-1").answer.message == "a"


def test_a_run_whose_lease_was_claimed_again_writes_nothing_and_is_told_to_stop(
    questions, monkeypatch
):
    """A run past its lease, still alive: the run that claimed it again answers it; the
    first one's stop says so, its steps and its answer are not written."""
    asked(questions)
    stops: list[bool] = []

    def first(question, scope, watch=None, spent=None, billed=None):
        monkeypatch.setattr(question_runner, "RUN_HOLDS", timedelta(hours=1))
        later = runner_over(
            questions, lambda q, scope, watch=None, spent=None, billed=None: answered("second")
        )
        assert later.run(EVENT) == {"status": "answered"}
        stops.append(runner.stop_of("p", question.id, question.lease).requested())
        return answered("first")

    monkeypatch.setattr(question_runner, "RUN_HOLDS", timedelta(0))  # past as it is claimed
    runner = runner_over(questions, first)

    assert runner.run(EVENT) == {"status": "lost"}
    assert stops == [True]
    assert questions.get("p", "question-1").answer.message == "second"


def test_a_claim_refuses_a_question_held_or_ended(questions):
    asked(questions)
    held = claim(questions, "p", "question-1", timedelta(minutes=16))
    assert held is not None and held.started_at is not None and held.lease is not None
    assert claim(questions, "p", "question-1", timedelta(minutes=16)) is None
    with pytest.raises(LeaseLost):
        QuestionRunner._kept(held, RunLease(token="other", until=held.lease.until), answered("a"))
    ended = QuestionRunner._kept(held, held.lease, answered("a"))
    questions.put(ended)
    assert claim(questions, "p", "question-1", timedelta(0)) is None  # answered: not running


def test_a_lease_is_stored_with_its_question_and_never_served(questions):
    asked(questions)
    held = claim(questions, "p", "question-1", timedelta(minutes=16))
    kept = questions.get("p", "question-1")
    assert kept.lease == held.lease
    assert "lease" not in kept.model_dump(mode="json")


def transaction_failure(*, recognized=True):
    from botocore.exceptions import ClientError

    return ClientError(
        {
            "Error": {"Code": "TransactionCanceledException", "Message": "test conflict"},
            "CancellationReasons": [{"Code": "None"}, {"Code": "TransactionConflict"}]
            if recognized
            else [],
        },
        "TransactWriteItems",
    )


@pytest.mark.parametrize("questions", ["dynamo"], indirect=True)
def test_a_transient_conversation_conflict_retries_claim_and_executes_once(questions, monkeypatch):
    asked(questions)
    original = questions._dynamo.meta.client.transact_write_items
    claims = []
    executions = []

    def conflict_once(**request):
        written = next(
            (item["Put"]["Item"] for item in request["TransactItems"] if "Put" in item), None
        )
        if written and json.loads(written["question"]).get("lease"):
            claims.append(request)
            if len(claims) == 1:
                raise transaction_failure()
        return original(**request)

    monkeypatch.setattr(questions._dynamo.meta.client, "transact_write_items", conflict_once)
    monkeypatch.setattr("adapters.persistence.question_store.random.uniform", lambda *_: 0)
    runner = runner_over(
        questions, lambda *_args, **_kwargs: executions.append("answer") or answered("done")
    )
    assert runner.run(EVENT) == {"status": "answered"}
    assert runner.run(EVENT) == {"status": "answered"}
    assert len(claims) == 2 and executions == ["answer"]
    assert questions.get("p", "question-1").answer.message == "done"


@pytest.mark.parametrize("questions", ["dynamo"], indirect=True)
@pytest.mark.parametrize("recognized", [False, True])
def test_persistent_claim_failure_is_terminal_without_running_a_model(
    questions, monkeypatch, recognized
):
    from application.analysis.deadlines import START_FAILED

    asked(questions)
    original = questions._dynamo.meta.client.transact_write_items
    error = transaction_failure(recognized=recognized)
    claims = []

    def fail_claim(**request):
        written = next(
            (item["Put"]["Item"] for item in request["TransactItems"] if "Put" in item), None
        )
        if written and json.loads(written["question"]).get("lease"):
            claims.append(request)
            raise error
        return original(**request)

    monkeypatch.setattr(questions._dynamo.meta.client, "transact_write_items", fail_claim)
    monkeypatch.setattr("adapters.persistence.question_store.random.uniform", lambda *_: 0)
    runner = runner_over(questions, lambda *_args: pytest.fail("failed claim executed"))
    with pytest.raises(type(error)) as raised:
        runner.run(EVENT)
    assert raised.value is error
    kept = questions.get("p", "question-1")
    assert len(claims) == (6 if recognized else 1)
    assert kept.status == "failed" and kept.error == START_FAILED
    assert kept.finished_at is not None and kept.lease is None and kept.answer is None
    assert runner.run(EVENT) == {"status": "failed"}


@pytest.mark.parametrize("state", ["live", "cancel_requested", "cancelled", "answered", "expired"])
def test_start_failure_preserves_competing_owner_cancellation_and_completion(
    questions, monkeypatch, state
):
    asked(questions, parent_id="parent")
    error = transaction_failure()
    written = []

    def failure(*_args, **_kwargs):
        current = questions.get("p", "question-1")
        if state in {"live", "expired"}:
            current.lease = RunLease(
                token="other",
                until=datetime.now(UTC) + timedelta(minutes=1 if state == "live" else -1),
            )
        elif state == "cancel_requested":
            current.cancel_requested = True
        else:
            current.status = state
            current.finished_at = datetime.now(UTC)
            if state == "answered":
                current.answer = Answer(
                    question="q", status="answered", message="other answer", knowledge_version=1
                )
        questions.put(current)
        written.append(questions.get("p", "question-1"))
        raise error

    monkeypatch.setattr(question_runner, "claim", failure)
    runner = runner_over(questions, lambda *_args: pytest.fail("failed claim executed"))
    advanced = []
    monkeypatch.setattr(runner, "_next_part", lambda *_args: advanced.append(True))
    with pytest.raises(type(error)):
        runner.run(EVENT)
    kept = questions.get("p", "question-1")
    if state in {"live", "cancelled", "answered"}:
        assert kept == written[0] and kept.rev == written[0].rev
    if state == "live":
        assert advanced == [] and kept.lease.token == "other"
    if state == "cancel_requested":
        assert kept.status == "cancelled" and kept.cancel_requested
    if state == "expired":
        assert kept.status == "failed" and kept.lease is None


def test_background_claim_failure_does_not_leave_an_orphan_running_question(questions, monkeypatch):
    from application.questions.question_starters import BackgroundQuestionStarter

    asked(questions)
    original = questions.put
    settled = threading.Event()
    error = transaction_failure(recognized=False)

    def fail_claim(question):
        if question.lease is not None:
            raise error
        original(question)
        if question.status == "failed":
            settled.set()

    monkeypatch.setattr(questions, "put", fail_claim)
    runner = runner_over(questions, lambda *_args: pytest.fail("failed claim executed"))
    starter = BackgroundQuestionStarter(runner)
    try:
        starter.start(questions.get("p", "question-1"))
        assert settled.wait(3)
    finally:
        starter.close()
    kept = questions.get("p", "question-1")
    assert kept.status == "failed" and kept.finished_at is not None


def test_a_new_lease_winning_during_start_failure_settlement_is_never_overwritten(
    questions, monkeypatch
):
    asked(questions, parent_id="parent")
    error = transaction_failure()
    original_put = questions.put
    raced = []

    def raced_put(question):
        if question.status == "failed" and not raced:
            raced.append(True)
            live = questions.get("p", "question-1")
            live.lease = RunLease(token="new-owner", until=datetime.now(UTC) + timedelta(minutes=1))
            original_put(live)
        original_put(question)

    def failed_claim(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(questions, "put", raced_put)
    monkeypatch.setattr(question_runner, "claim", failed_claim)
    runner = runner_over(questions, lambda *_: pytest.fail("failed delivery executed"))
    advanced = []
    monkeypatch.setattr(runner, "_next_part", lambda *_: advanced.append(True))
    with pytest.raises(type(error)):
        runner.run(EVENT)
    current = questions.get("p", "question-1")
    assert raced and current.status == "running"
    assert current.lease.token == "new-owner"
    assert advanced == []
