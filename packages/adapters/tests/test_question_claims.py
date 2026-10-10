"""A question is answered by one run however often it is delivered, in memory and in the
table (moto). Before, a delivery read the question running and wrote its start over it;
a second delivery while the first ran did the same, and both ran the model and the
queries. Now a run claims the question (question_store.claim): written over the rev it
read, with a lease of its own; a second delivery, read at the same rev or after, finds
it held and runs nothing. A lease past its time (its run died) is claimed again, and the
run that held it writes nothing more."""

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

    def put_after_both_read(question):
        if not getattr(waited, "once", False):  # each delivery's first write: its claim
            waited.once = True
            both_read.wait(10)
        put(question)

    monkeypatch.setattr(questions, "put", put_after_both_read)
    said: list[dict] = []
    returned = threading.Event()

    def answering(question, scope, watch=None):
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

    def answering(question, scope, watch=None):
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
        questions, lambda q, scope, watch=None: runs.append(q.lease.token) or answered("a")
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

    def first(question, scope, watch=None):
        monkeypatch.setattr(question_runner, "RUN_HOLDS", timedelta(hours=1))
        later = runner_over(questions, lambda q, scope, watch=None: answered("second"))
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
