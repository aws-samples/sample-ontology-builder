"""The question store on DynamoDB's own semantics (moto): an item over 400 KB is refused,
so a question too large for one item keeps its body in S3 and reads back whole."""

import json
from datetime import UTC, datetime, timedelta

import boto3
import pytest
from moto import mock_aws
from pydantic import ValidationError

from adapters.persistence.artifacts import S3ArtifactStore
from adapters.persistence.question_store import (
    DynamoConversationRepository,
    DynamoQuestionRepository,
)
from adapters.persistence.verified_store import DynamoVerifiedRepository
from application.questions.conversation_state import previous_of
from application.questions.evaluation import CaseResult, EvaluationReport
from application.questions.evaluation import read_stored as read_stored_report
from application.questions.question_store import (
    INLINE_MOST,
    Conversation,
    OntopRun,
    Question,
    QuestionChanged,
    read_stored,
    stored_json,
    with_progress,
)
from application.questions.verified_store import InMemoryVerifiedRepository, VerifiedQuery
from application.questions.verified_store import stored_json as stored_case
from core.query.answer import Answer
from core.query.column_schema import ColumnRole, ColumnSchema
from core.query.previous_answer import following, payload
from core.query.spec import QuerySpec

TABLE = "knoria-test"
BUCKET = "knoria-artifacts"
ASKED = datetime(2026, 9, 28, tzinfo=UTC)


@pytest.fixture
def aws(monkeypatch):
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
            Bucket=BUCKET,
            CreateBucketConfiguration={"LocationConstraint": "ap-northeast-2"},
        )
        yield


def conversation(conversation_id: str) -> Conversation:
    return Conversation(
        id=conversation_id,
        project_id="p",
        title="t",
        created_by="alice",
        created_at=ASKED,
        updated_at=ASKED,
    )


@pytest.fixture
def repo(aws):
    # The conversations the questions are asked in: a question is held by one that exists.
    for c in ("c", "d"):
        DynamoConversationRepository(TABLE).put(conversation(c))
    return DynamoQuestionRepository(TABLE, S3ArtifactStore(BUCKET))


def bodies() -> list[str]:
    listed = boto3.client("s3").list_objects_v2(Bucket=BUCKET)
    return sorted(o["Key"] for o in listed.get("Contents", []))


@pytest.mark.parametrize("large", [False, True])
def test_column_roles_roundtrip_through_inline_and_artifact_question_bodies(repo, large):
    schema = ColumnSchema(columns=(ColumnRole(role="dimension"), ColumnRole(role="measure")))
    original = answered([["x" * (200_000 if large else 1), "12"]] * 2)
    original.answer.column_schema = schema
    repo.put(original)
    restored = repo.get("p", original.id)
    assert restored.answer.column_schema == schema
    assert restored.answer.columns == original.answer.columns
    assert restored.answer.rows == original.answer.rows
    assert bool(bodies()) == large


def item(question_id: str = "question-1") -> dict:
    return (
        boto3.resource("dynamodb")
        .Table(TABLE)
        .get_item(Key={"PK": "PROJECT#p", "SK": f"QUESTION#{question_id}"})["Item"]
    )


def answered(
    rows: list[list[str | None]],
    *,
    question_id: str = "question-1",
    conversation: str = "c",
    minutes: int = 0,
    **update,
) -> Question:
    return Question(
        id=question_id,
        project_id="p",
        conversation_id=conversation,
        question="모든 유저의 일별 매출",
        asked_by="u",
        asked_at=ASKED + timedelta(minutes=minutes),
        status="answered",
        answer=Answer(
            question="모든 유저의 일별 매출",
            status="answered",
            engine="direct",
            knowledge_version=1,
            columns=[f"c{i}" for i in range(len(rows[0]) if rows else 0)],
            rows=rows,
        ),
        **update,
    )


def wide(n: int, text: str = "게임") -> list[list[str | None]]:
    return [[f"user-{i:08d}", "2026-09-01", str(i * 1234567), text, None] for i in range(n)]


def test_an_answer_over_one_item_is_stored_and_reads_back_whole(repo):
    # The reviewer's repro: 10,000 rows of 5 columns, 0.9 MB, refused as one item.
    question = answered(wide(10_000))

    repo.put(question)

    assert repo.get("p", "question-1") == question
    assert item()["body_key"] in bodies()


def test_large_running_preview_uses_body_storage_and_is_absent_from_legacy_inline_body(repo):
    from application.questions.answer_scope import within_scope
    from application.questions.calculation_preview import publish
    from application.questions.question_store import RunLease
    from core.query.firewall import EVERYTHING

    question = answered(wide(1000, "synthetic cell " * 40))
    result = question.answer.model_copy(update={"sql": "SELECT c0 FROM dw.synthetic"})
    running = question.model_copy(
        update={
            "status": "running",
            "answer": None,
            "lease": RunLease(
                token="private-preview-run",
                until=datetime.now(UTC) + timedelta(minutes=5),
            ),
        }
    )
    repo.put(running)
    assert publish(repo, running, result, EVERYTHING)
    held = item(running.id)
    assert "body_key" in held
    inline = json.loads(held["question"])
    assert "pending_calculation" not in inline
    assert "calculation_preview" not in inline
    read = repo.get("p", running.id)
    assert read.status == "running" and read.answer is None
    assert read.pending_calculation.run_token == "private-preview-run"
    assert "synthetic cell" not in read.model_dump_json()
    shown = within_scope(read, EVERYTHING, lambda name: name)
    assert shown.calculation_preview.answer.rows == result.rows
    assert shown.revision == shown.calculation_preview.revision
    assert "private-preview-run" not in shown.model_dump_json()


def test_progress_is_kept_with_the_question_bounded_and_not_part_of_public_json(repo):
    question = answered([["1"]])
    for number in range(300):
        question = with_progress(question, stage="queryspec", step=str(number), tried=[])
    repo.put(question)
    stored = repo.get("p", question.id)
    assert stored.progress == question.progress
    assert len(stored.progress) == 256
    assert (stored.progress[0].sequence, stored.progress[-1].sequence) == (45, 300)
    assert "progress" not in stored.model_dump(mode="json")
    assert json.loads(item()["question"])["progress"][-1]["sequence"] == 300
    repeated = with_progress(stored, stage="queryspec", step="299", tried=[])
    assert repeated.progress == stored.progress


def test_a_stale_progress_write_cannot_undo_cancellation_or_overwrite_new_history(repo):
    first = with_progress(answered([["1"]]), stage="queryspec", step="interpret", tried=[])
    repo.put(first)
    stale = repo.get("p", first.id)
    latest = with_progress(first, stage="queryspec", step="query", tried=[])
    latest.cancel_requested = True
    repo.put(latest)
    with pytest.raises(QuestionChanged):
        repo.put(with_progress(stale, stage="direct", step="", tried=["queryspec"]))
    stored = repo.get("p", first.id)
    assert stored.cancel_requested
    assert [(event.stage, event.step) for event in stored.progress] == [
        ("queryspec", "interpret"),
        ("queryspec", "query"),
    ]


def test_a_release_that_reads_only_the_item_reads_the_question_without_its_rows(repo):
    # A rollback: the release before bodies moved reads `question` and nothing else.
    question = answered(wide(10_000), ontop=OntopRun(status="answered", rows=wide(10_000)))

    repo.put(question)

    before = Question.model_validate_json(item()["question"])
    assert before.status == "answered" and before.answer and before.ontop
    assert before.answer.rows == [] and before.ontop.rows == []
    assert before.answer.columns == question.answer.columns


def test_a_small_question_stays_inline_with_no_body(repo):
    question = answered(wide(10))

    repo.put(question)

    assert repo.get("p", "question-1") == question
    assert "body_key" not in item() and bodies() == []


def test_the_limit_is_bytes_not_characters(repo):
    # Korean text is 3 bytes a character: under the limit counted in characters, over it
    # in bytes, which is what DynamoDB counts.
    n = 100
    while len(answered(wide(n, "가" * 60)).model_dump_json().encode()) <= INLINE_MOST:
        n += 100
    question = answered(wide(n, "가" * 60))
    assert len(question.model_dump_json()) < INLINE_MOST

    repo.put(question)

    assert repo.get("p", "question-1") == question
    assert "body_key" in item()


def test_every_large_part_of_a_question_is_counted_not_only_answer_rows(repo):
    # Few answer rows, a large Ontop comparison beside them.
    question = answered(
        wide(3), ontop=OntopRun(status="answered", columns=list("abcde"), rows=wide(10_000))
    )

    repo.put(question)

    assert repo.get("p", "question-1") == question


def test_a_question_at_the_limit_stays_inline_and_one_past_it_moves(repo):
    base = answered([["x" * 10]])
    room = INLINE_MOST - len(stored_json(base).encode())
    at = answered([["x" * (10 + room)]], question_id="question-1")
    past = answered([["x" * (10 + room + 1)]], question_id="question-2")
    assert len(stored_json(at).encode()) == INLINE_MOST

    repo.put(at)
    repo.put(past)

    assert "body_key" not in item("question-1")
    assert "body_key" in item("question-2")
    assert repo.get("p", "question-1") == at and repo.get("p", "question-2") == past


def test_moved_questions_read_back_in_a_conversation_and_in_the_list(repo):
    for c in ("c", "d"):
        DynamoConversationRepository(TABLE).put(conversation(c))
    small = answered(wide(5), question_id="question-1", minutes=0)
    large = answered(wide(10_000), question_id="question-2", minutes=1)
    other = answered(wide(10_000), question_id="question-3", conversation="d", minutes=2)
    for question in (small, large, other):
        repo.put(question)

    assert repo.in_conversation("p", "c") == [small, large]
    assert repo.list("p", 10) == [other, large, small]


def test_a_question_written_before_bodies_moved_reads_as_it_was(repo):
    question = answered(wide(5))
    boto3.resource("dynamodb").Table(TABLE).put_item(
        Item={
            "PK": "PROJECT#p",
            "SK": "QUESTION#question-1",
            "conversation_id": "c",
            "question": question.model_dump_json(),
        }
    )

    assert repo.get("p", "question-1") == question


def test_a_body_written_again_replaces_its_old_one_and_a_small_one_removes_it(repo):
    first = answered(wide(10_000))
    second = answered(wide(10_001))

    repo.put(first)
    repo.put(first)
    assert len(bodies()) == 1
    # Each a write over the one read before it.
    second = second.at_rev(first.rev)
    repo.put(second)
    assert bodies() == [item()["body_key"]]
    repo.put(answered(wide(5)).at_rev(second.rev))

    assert bodies() == []


def test_a_body_is_kept_under_the_projects_folder_project_deletion_empties(repo):
    repo.put(answered(wide(10_000)))

    assert item()["body_key"].startswith("projects/p/questions/question-1/")


def test_a_body_that_cannot_be_written_leaves_the_item_as_it_was(repo, monkeypatch):
    running = answered(wide(1)).model_copy(update={"status": "running", "answer": None})
    repo.put(running)

    def refused(*_args, **_kwargs):
        raise RuntimeError("s3 down")

    monkeypatch.setattr(repo._bodies, "put_json", refused)
    with pytest.raises(RuntimeError):
        repo.put(answered(wide(10_000)))

    # Never a pointer to a body that is not there.
    assert repo.get("p", "question-1") == running


def test_a_body_read_from_s3_is_logged_by_its_size_and_time_not_its_words(repo, caplog):
    import json

    repo.put(answered(wide(10_000)))
    repo.put(answered(wide(5), question_id="question-2"))
    caplog.set_level("INFO", logger="application.questions.question_store")

    repo.get("p", "question-1")
    repo.get("p", "question-2")

    [line] = [r.getMessage() for r in caplog.records if "question.body_read" in r.getMessage()]
    found = json.loads(line.removeprefix("question.body_read "))
    assert set(found) == {"question_hash", "bytes", "ms"}
    assert found["bytes"] > INLINE_MOST
    assert "question-1" not in line and "매출" not in line


def test_the_list_holds_its_limit_of_questions_past_one_page_of_the_table(repo):
    """DynamoDB answers a query 1 MB at a time: inline questions near INLINE_MOST fill a
    page with two, and a list of four holds four, the newest first, no more."""
    base = answered([["x" * 10]])
    room = INLINE_MOST - len(base.model_dump_json().encode())
    large = [
        answered([["x" * (10 + room)]], question_id=f"question-{n}", minutes=n) for n in range(5)
    ]
    for question in large:
        repo.put(question)
    assert all("body_key" not in item(q.id) for q in large)

    assert repo.list("p", 4) == large[:0:-1]
    assert repo.list("p", 10) == large[::-1]


def test_a_conversation_is_read_by_the_questions_it_holds_not_by_every_question(repo, monkeypatch):
    conversations = DynamoConversationRepository(TABLE)
    for c in ("c", "d"):
        conversations.put(conversation(c))
    mine = [answered(wide(1), question_id=f"question-{i}", minutes=i) for i in (1, 2)]
    for question in [*mine, answered(wide(1), question_id="question-3", conversation="d")]:
        repo.put(question)

    table = repo._table
    monkeypatch.setattr(table, "query", lambda **_: pytest.fail("read every question"))
    # Read at once, as the screen polls just after asking: no index lags behind.
    assert repo.in_conversation("p", "c") == mine


def test_a_conversation_written_again_keeps_the_questions_it_holds(repo):
    conversations = DynamoConversationRepository(TABLE)
    conversations.put(conversation("c"))
    question = answered(wide(1), question_id="question-1")
    repo.put(question)
    conversations.put(conversation("c").model_copy(update={"title": "again"}))

    assert repo.in_conversation("p", "c") == [question]
    assert conversations.get("p", "c").title == "again"


def test_questions_written_before_conversations_held_them_are_given_to_theirs(repo):
    from adapters.persistence.question_store import hold_in_conversations

    DynamoConversationRepository(TABLE).put(conversation("c"))
    question = answered(wide(1), question_id="question-1")
    repo.put(question)
    boto3.resource("dynamodb").Table(TABLE).update_item(  # as a release before wrote it
        Key={"PK": "PROJECT#p", "SK": "CONVERSATION#c"}, UpdateExpression="REMOVE question_ids"
    )
    assert repo.in_conversation("p", "c") == []

    said = hold_in_conversations(boto3.resource("dynamodb").Table(TABLE), "p", apply=True)

    assert said == {"conversations": 1, "questions": 1}
    assert repo.in_conversation("p", "c") == [question]
    assert hold_in_conversations(boto3.resource("dynamodb").Table(TABLE), "p", apply=True) == {
        "conversations": 1,
        "questions": 1,
    }  # again: the same, nothing doubled


def test_a_question_whose_conversation_cannot_hold_it_is_not_written_at_all(repo):
    """One write, the question and its place in the conversation: never a question that
    is there and listed nowhere."""
    from application.questions.question_store import ConversationMissing

    question = answered(wide(1), question_id="question-1", conversation="gone")
    with pytest.raises(ConversationMissing) as refused:
        repo.put(question)

    assert refused.value.code == "question.conversation_missing"
    assert repo.get("p", "question-1") is None


def test_a_question_moved_to_another_conversation_is_held_by_that_one_alone(repo):
    conversations = DynamoConversationRepository(TABLE)
    for c in ("c", "d"):
        conversations.put(conversation(c))
    question = answered(wide(1), question_id="question-1")
    repo.put(question)
    moved = question.model_copy(update={"conversation_id": "d"})
    repo.put(moved)

    assert repo.in_conversation("p", "c") == []
    assert repo.in_conversation("p", "d") == [moved]
    held = (
        boto3.resource("dynamodb")
        .Table(TABLE)
        .get_item(Key={"PK": "PROJECT#p", "SK": "CONVERSATION#c"})["Item"]
    )
    assert "question-1" not in held.get("question_ids", set())  # taken from the one it left


@pytest.mark.parametrize("conversation_id", ["c", ""], ids=["in a conversation", "alone"])
def test_a_question_written_since_it_was_read_refuses_the_older_read(repo, conversation_id):
    """Each write names the one it read (rev, the item's own attribute): a read older
    than the last write is refused, in the conversation's transaction too."""
    from application.questions.question_store import QuestionChanged

    repo.put(answered([["1"]], conversation=conversation_id))
    first = repo.get("p", "question-1")
    second = repo.get("p", "question-1")
    assert first.rev == 1

    repo.put(first.model_copy(update={"verified_id": "v-1"}))
    with pytest.raises(QuestionChanged):
        repo.put(second.model_copy(update={"ontop": OntopRun(status="failed")}))
    assert repo.get("p", "question-1").verified_id == "v-1"
    assert repo.get("p", "question-1").rev == 2


def test_rev_is_the_item_s_alone_never_in_the_stored_body(repo):
    repo.put(answered([["1"]]))
    stored = item()
    assert stored["rev"] == 1 and '"rev"' not in stored["question"]


def test_an_update_reads_again_and_applies_its_change_to_what_was_written_since(repo):
    from application.questions.question_store import update

    repo.put(answered([["1"]]))
    stale = repo.get("p", "question-1")
    repo.put(stale.model_copy(update={"verified_id": "v-1"}))  # written in between
    seen = []

    def remembered(q: Question) -> Question:
        seen.append(q.verified_id)
        return q.model_copy(update={"remembered": [*q.remembered, 0]})

    got = update(repo, "p", "question-1", remembered)
    final = repo.get("p", "question-1")
    assert (final.verified_id, final.remembered) == ("v-1", [0])
    assert got is not None and got.rev == final.rev and seen == ["v-1"]


def test_an_update_that_keeps_meeting_writes_says_so(repo, monkeypatch):
    from application.questions import question_store
    from application.questions.question_store import QuestionChanged, update

    repo.put(answered([["1"]]))
    monkeypatch.setattr(question_store, "_pause", lambda attempt: None)

    def racing(q: Question) -> Question:
        # Someone else writes before each of this update's writes.
        repo.put(repo.get("p", "question-1").model_copy(update={"error": "x"}))
        return q.model_copy(update={"verified_id": "v"})

    with pytest.raises(QuestionChanged):
        update(repo, "p", "question-1", racing, tries=3)
    assert repo.get("p", "question-1").verified_id == ""


@pytest.mark.parametrize("rows", [[["a"]], wide(10_000)])
def test_a_plan_crash_record_is_stored_with_its_answer_and_never_served(repo, rows):
    """Answer.plan_crash (the spec compiled, the plan's frames) is read back by operators
    from the store, inline or from a body in S3; an answer as served has none."""
    from core.query.answer import PlanCrash
    from core.query.spec import QuerySpec

    crash = PlanCrash(
        spec_hash="h1",
        spec=QuerySpec(answerable=True),
        error="PlanBug: bug.unconsumed",
        frames=["check.py:check:101"],
    )
    question = answered(rows)
    question = question.model_copy(
        update={"answer": question.answer.model_copy(update={"plan_crash": crash})}
    )
    repo.put(question)
    assert repo.get("p", "question-1").answer.plan_crash == crash
    served = question.model_dump(mode="json")
    assert "plan_crash" not in served["answer"] and "check.py" not in json.dumps(served)


@pytest.mark.parametrize("rows", [[["a"]], wide(10_000)])
def test_the_documents_definitions_an_answer_was_read_with_are_stored_and_never_served(repo, rows):
    """Answer.document_definitions (core.query.definitions_read) is read back from the store,
    inline or from a body in S3, none read ({}) apart from none recorded (None: an answer
    stored before they were); an answer as served has none."""
    for n, read in enumerate(({"doc-1#c-1": "d1"}, {}, None)):
        question = answered(rows, question_id=f"question-{n}")
        question = question.model_copy(
            update={"answer": question.answer.model_copy(update={"document_definitions": read})}
        )
        repo.put(question)
        assert repo.get("p", f"question-{n}").answer.document_definitions == read
        assert "document_definitions" not in question.model_dump(mode="json")["answer"]


@pytest.mark.parametrize(
    ("code", "reasons", "attempts"),
    [
        ("TransactionCanceledException", ["None", "TransactionConflict"], 6),
        ("TransactionConflictException", [], 6),
        ("TransactionCanceledException", [], 1),
        ("TransactionCanceledException", ["None", "ValidationError"], 1),
        ("TransactionCanceledException", ["TransactionConflict", "ConditionalCheckFailed"], 1),
        ("TransactionCanceledException", ["TransactionConflict", "ValidationError"], 1),
        ("AccessDeniedException", ["None", "TransactionConflict"], 1),
    ],
)
def test_only_recognized_transaction_conflicts_receive_bounded_retries(
    repo, monkeypatch, code, reasons, attempts
):
    from botocore.exceptions import ClientError

    error = ClientError(
        {
            "Error": {"Code": code, "Message": "test failure"},
            "CancellationReasons": [{"Code": reason} for reason in reasons],
        },
        "TransactWriteItems",
    )
    calls = []

    def fail(**request):
        calls.append(request)
        raise error

    monkeypatch.setattr(repo._dynamo.meta.client, "transact_write_items", fail)
    monkeypatch.setattr("adapters.persistence.question_store.random.uniform", lambda *_: 0)
    with pytest.raises(ClientError) as raised:
        repo._transaction([])
    assert raised.value is error
    assert len(calls) == attempts


def test_transaction_failure_logs_codes_without_provider_messages_or_values(
    repo, monkeypatch, caplog
):
    from botocore.exceptions import ClientError

    error = ClientError(
        {
            "Error": {
                "Code": "TransactionCanceledException",
                "Message": "private provider SQL SELECT secret",
            },
            "CancellationReasons": [
                {"Code": "None"},
                {
                    "Code": "ValidationError",
                    "Message": "private-value",
                    "Item": {"secret": "customer"},
                },
            ],
        },
        "TransactWriteItems",
    )

    def fail(**_request):
        raise error

    monkeypatch.setattr(repo._dynamo.meta.client, "transact_write_items", fail)
    with pytest.raises(ClientError):
        repo._transaction([])
    assert "question.transaction_failed code=TransactionCanceledException" in caplog.text
    assert "reasons=None,ValidationError attempts=1" in caplog.text
    assert (
        "private" not in caplog.text
        and "secret" not in caplog.text
        and "customer" not in caplog.text
    )


def test_expected_revision_conflict_does_not_log_transaction_failure(repo, monkeypatch, caplog):
    from botocore.exceptions import ClientError

    error = ClientError(
        {
            "Error": {"Code": "TransactionCanceledException"},
            "CancellationReasons": [{"Code": "ConditionalCheckFailed"}, {"Code": "None"}],
        },
        "TransactWriteItems",
    )

    def fail(**_request):
        raise error

    monkeypatch.setattr(repo._dynamo.meta.client, "transact_write_items", fail)
    with pytest.raises(ClientError):
        repo._transaction([])
    assert "question.transaction_failed" not in caplog.text


# What a later release stored, read by this one after a rollback: an answer whose
# specification has a shape this release has no words for is read without it, every list it
# is in with it, and is written back as it was (application/questions/later_specs.py).
FIGURE = {"label": "Sales", "expression": {"column": {"table": "dw.sales", "column": "amount"}}}
KNOWN = {"answerable": True, "reason": "r", "measures": [{**FIGURE, "aggregation": "sum"}]}
# Shapes of a later release: a part of a condition, of an expression, a kind of figure. Their
# names are made up: this release learns a real one some day.
LATER = {
    "a condition": {
        **KNOWN,
        "filters": [{"any_of": [{"a_later_part": {"table": "dw.sales", "each": ["id"]}}]}],
    },
    "an expression": {
        **KNOWN,
        "measures": [{**FIGURE, "aggregation": "sum", "expression": {"a_later_part": {"of": 1}}}],
    },
    "a kind of figure": {**KNOWN, "measures": [{**FIGURE, "aggregation": "a_later_kind"}]},
}
SQL = "SELECT SUM(amount) FROM dw.sales"


def later(spec: dict, question_id: str = "question-1", **more) -> str:
    """The stored body of an answer a later release computed by `spec`."""
    whole = answered([["1"], ["2"]], question_id=question_id)
    assert whole.answer is not None
    whole.answer.sql, whole.answer.engine = SQL, "queryspec"
    body = json.loads(stored_json(whole))
    body["answer"] |= {"spec": spec, "written": spec} | more
    return json.dumps(body)


def put(body: str) -> None:
    kept = json.loads(body)
    boto3.resource("dynamodb").Table(TABLE).put_item(
        Item={
            "PK": f"PROJECT#{kept['project_id']}",
            "SK": f"QUESTION#{kept['id']}",
            "conversation_id": kept["conversation_id"],
            "question": body,
            "rev": 1,
        }
    )


@pytest.mark.parametrize("shape", LATER)
def test_an_answer_of_a_later_shape_is_read_without_its_specification(repo, shape):
    assert QuerySpec.model_validate(KNOWN).measures[0].label == "Sales"
    with pytest.raises(ValidationError):
        QuerySpec.model_validate(LATER[shape], context={"stored": True})
    put(later(LATER[shape]))
    repo.put(answered([["3"]], question_id="question-2", minutes=1))

    found = repo.get("p", "question-1")

    assert found is not None and found.answer is not None
    assert (found.answer.spec, found.answer.written) == (None, None)
    assert (found.answer.sql, found.answer.rows) == (SQL, [["1"], ["2"]])
    assert [q.id for q in repo.list("p", 10)] == ["question-2", "question-1"]


def test_the_conversation_it_is_in_is_read_and_a_follow_up_is_answered_from_its_sql(repo):
    put(later(LATER["a condition"]))
    held = DynamoConversationRepository(TABLE)
    boto3.resource("dynamodb").Table(TABLE).update_item(
        Key={"PK": "PROJECT#p", "SK": "CONVERSATION#c"},
        UpdateExpression="ADD question_ids :q",
        ExpressionAttributeValues={":q": {"question-1"}},
    )
    assert held.get("p", "c") is not None

    turns = repo.in_conversation("p", "c")

    assert [q.id for q in turns] == ["question-1"]
    after = answered([], question_id="question-2", minutes=1)
    previous = previous_of(turns, after)
    assert previous is not None and previous.spec is None
    with following(previous):
        said = payload("spec")["previous_answer"]
    assert "spec" not in said and "SUM" in said["sql"]


def test_it_is_written_back_as_it_was(repo):
    body = later(LATER["a condition"])
    put(body)
    found = repo.get("p", "question-1")
    assert found is not None

    repo.put(found.model_copy(update={"feedback": "down"}))

    kept = json.loads(item("question-1")["question"])
    assert kept["feedback"] == "down"
    assert kept["answer"]["spec"] == kept["answer"]["written"] == LATER["a condition"]
    again = repo.get("p", "question-1")
    assert again is not None and again.answer is not None and again.answer.spec is None
    # An answer given since is that answer's: nothing of the one before it is written.
    repo.put(again.model_copy(update={"answer": answered([["9"]]).answer}))
    assert json.loads(item("question-1")["question"])["answer"]["spec"] is None


def test_a_specification_it_reads_stays_whole_and_only_the_other_is_left_out(repo):
    put(later(KNOWN, written=LATER["a condition"]))
    found = repo.get("p", "question-1")
    assert found is not None and found.answer is not None
    assert found.answer.spec == QuerySpec.model_validate(KNOWN)
    assert found.answer.written is None
    assert json.loads(stored_json(found))["answer"]["written"] == LATER["a condition"]


def test_the_writers_own_words_go_with_the_specification_the_code_settled(repo):
    # The code added to `spec` what `written` does not hold (a rule of the documents'): read
    # alone, the writer's would be an example of what was never computed.
    put(later(LATER["a condition"], written=KNOWN))
    found = repo.get("p", "question-1")
    assert found is not None and found.answer is not None
    assert (found.answer.spec, found.answer.written) == (None, None)
    kept = json.loads(stored_json(found))["answer"]
    assert (kept["spec"], kept["written"]) == (LATER["a condition"], KNOWN)


def test_an_evaluation_a_later_release_ran_is_read_to_be_compared():
    ran = EvaluationReport(
        project_id="p",
        knowledge_version=3,
        started_at=ASKED,
        cases=[
            CaseResult(id="one", question="Sales?", tags=[], status="answered", match=True, sql=SQL)
        ],
    )
    body = json.loads(ran.model_dump_json())
    body["cases"][0]["spec"] = LATER["a kind of figure"]
    with pytest.raises(ValidationError):
        EvaluationReport.model_validate_json(json.dumps(body), context={"stored": True})
    assert read_stored_report(json.dumps(body)) == ran


def test_a_record_that_cannot_be_read_for_anything_else_is_refused():
    body = json.loads(later(LATER["a condition"]))
    body["asked_at"] = "not a time"
    with pytest.raises(ValidationError):
        read_stored(json.dumps(body))
    body = json.loads(later(KNOWN))
    body["answer"]["rows"] = "no rows"
    with pytest.raises(ValidationError):
        read_stored(json.dumps(body))


@pytest.mark.parametrize("kind", ["memory", "dynamo"])
def test_a_confirmed_answer_is_listed_as_an_sql_example_and_kept_whole(aws, kind):
    case = VerifiedQuery(
        id="case-1",
        project_id="p",
        question="How much was sold?",
        sql=SQL,
        tables=["dw.sales"],
        engine="queryspec",
        question_id="question-1",
        confirmed_by="alice",
        confirmed_at=datetime(2026, 9, 28, tzinfo=UTC),
        knowledge_version=3,
        revision="first",
    )
    body = json.dumps(json.loads(stored_case(case)) | {"spec": LATER["a condition"]})
    cases = InMemoryVerifiedRepository() if kind == "memory" else DynamoVerifiedRepository(TABLE)
    plain = cases.create(case.model_copy(update={"id": "case-2"}))

    def kept() -> dict:
        if isinstance(cases, InMemoryVerifiedRepository):
            return json.loads(cases._items["p", "case-1"])
        key = {"PK": "PROJECT#p", "SK": "VERIFIED#case-1"}
        return json.loads(
            boto3.resource("dynamodb").Table(TABLE).get_item(Key=key)["Item"]["verified"]
        )

    if isinstance(cases, InMemoryVerifiedRepository):
        cases._items["p", "case-1"] = body
    else:
        boto3.resource("dynamodb").Table(TABLE).put_item(
            Item={
                "PK": "PROJECT#p",
                "SK": "VERIFIED#case-1",
                "verified": body,
                "revision": "first",
            }
        )

    assert {c.id for c in cases.list("p")} == {"case-1", "case-2"}
    found = cases.get("p", "case-1")
    assert found is not None and found.spec is None and found.sql == SQL
    assert cases.get_many("p", ("case-1", "case-2"))["case-1"].spec is None
    assert cases.replace(found.model_copy(update={"status": "suspended"}))
    assert (kept()["status"], kept()["spec"]) == ("suspended", LATER["a condition"])
    assert plain.spec is None and "spec" not in plain._unread
