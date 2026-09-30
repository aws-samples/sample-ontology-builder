"""Each store's in-memory stand-in behaves as its DynamoDB store (on moto): the same
reads for the same writes. The API's tests run on the stand-ins, so a difference here is
a behaviour the tests would pass and the deployed app would not have."""

from datetime import UTC, datetime, timedelta

import boto3
import pytest
from moto import mock_aws

from knoria_api.change_store import ChangeSet, DynamoChangeRepository, InMemoryChangeRepository
from knoria_api.chat_store import DynamoChatRepository, InMemoryChatRepository, KnowledgeChat
from knoria_api.csv_import import DynamoUploadRepository, InMemoryUploadRepository
from knoria_api.csv_warehouse import Upload
from knoria_api.document_store import DynamoDocumentRepository, InMemoryDocumentRepository
from knoria_api.question_store import (
    Conversation,
    DynamoConversationRepository,
    InMemoryConversationRepository,
    InMemoryQuestionRepository,
    Question,
    QuestionChanged,
)
from knoria_api.source_store import DynamoSourceRepository, InMemorySourceRepository, Source
from knoria_api.verified_store import (
    DynamoVerifiedRepository,
    InMemoryVerifiedRepository,
    VerifiedQuery,
)
from knoria_core.documents.model import Document
from knoria_core.sources.athena_glue import AthenaGlueConfig

TABLE = "knoria-contract"
AT = datetime(2026, 9, 30, tzinfo=UTC)


@pytest.fixture(params=["memory", "dynamo"])
def kind(request, monkeypatch):
    if request.param == "memory":
        yield "memory"
        return
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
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
        yield "dynamo"


def store(kind, memory, dynamo):
    return memory() if kind == "memory" else dynamo(TABLE)


def later(minutes: int) -> datetime:
    return AT + timedelta(minutes=minutes)


def test_change_sets_read_back_newest_first_and_by_project(kind):
    changes = store(kind, InMemoryChangeRepository, DynamoChangeRepository)

    def change(i, project="p"):
        return ChangeSet(
            id=f"change-{i}",
            project_id=project,
            title=f"t{i}",
            changes=[],
            status="pending",
            author="alice",
            created_at=later(i),
            base_version=1,
        )

    for c in (change(1), change(2), change(3, "q")):
        changes.put(c)
    changes.put(change(1).model_copy(update={"status": "applied"}))  # written again

    assert changes.get("p", "change-1").status == "applied"
    assert changes.get("p", "change-9") is None
    assert [c.id for c in changes.list("p")] == ["change-2", "change-1"]


def test_sources_read_back_by_project(kind):
    sources = store(kind, InMemorySourceRepository, DynamoSourceRepository)
    config = AthenaGlueConfig(
        role_arn="arn:aws:iam::123456789012:role/R",
        region="ap-northeast-2",
        databases=["dw"],
        output_location="s3://r/",
    )
    made = [
        Source(
            id=f"source-{i}",
            project_id=project,
            kind="athena_glue",
            name=f"s{i}",
            config=config,
            created_at=later(i),
            updated_at=later(i),
        )
        for i, project in ((1, "p"), (2, "p"), (3, "q"))
    ]
    for s in made:
        sources.put(s)

    assert sources.get("p", "source-1") == made[0]
    assert sources.get("q", "source-1") is None
    assert sorted(s.id for s in sources.list("p")) == ["source-1", "source-2"]


def test_verified_queries_read_back_newest_first_and_go_when_deleted(kind):
    verified = store(kind, InMemoryVerifiedRepository, DynamoVerifiedRepository)
    made = [
        VerifiedQuery(
            id=f"verified-{i}",
            project_id="p",
            question="q",
            sql="SELECT 1",
            tables=["dw.t"],
            engine="queryspec",
            question_id=f"question-{i}",
            confirmed_by="alice",
            confirmed_at=later(i),
            knowledge_version=1,
        )
        for i in (1, 2, 3)
    ]
    for v in made:
        verified.put(v)
    verified.delete("p", "verified-2")
    verified.delete("p", "verified-9")  # none: no error

    assert verified.get("p", "verified-1") == made[0]
    assert verified.get("p", "verified-2") is None
    assert [v.id for v in verified.list("p")] == ["verified-3", "verified-1"]


def test_conversations_read_back_by_their_user_most_recently_updated_first(kind):
    conversations = store(kind, InMemoryConversationRepository, DynamoConversationRepository)

    def conversation(i, user="alice"):
        return Conversation(
            id=f"conversation-{i}",
            project_id="p",
            title=f"t{i}",
            created_by=user,
            created_at=later(i),
            updated_at=later(i),
        )

    for c in (conversation(1), conversation(2), conversation(3, "bob")):
        conversations.put(c)
    conversations.put(conversation(1).model_copy(update={"updated_at": later(9)}))

    assert conversations.get("p", "conversation-3").created_by == "bob"
    assert [c.id for c in conversations.of_user("p", "alice")] == [
        "conversation-1",
        "conversation-2",
    ]


def test_documents_read_back_newest_first_and_count_their_extraction(kind):
    documents = store(kind, InMemoryDocumentRepository, DynamoDocumentRepository)

    def document(i):
        return Document(
            id=f"document-{i}",
            project_id="p",
            name=f"d{i}.md",
            media_type="text/markdown",
            uploaded_by="alice",
            uploaded_at=later(i),
        )

    for d in (document(1), document(2)):
        documents.put(d)
    documents.add_extracted("p", "document-1", 3, 1)
    documents.add_extracted("p", "document-1", 4, 2)
    documents.add_extracted("p", "document-1", 4, 2)  # a batch counted twice: once
    documents.delete("p", "document-2")

    assert documents.get("p", "document-1").extracted == 7
    assert documents.get("p", "document-2") is None
    assert [d.id for d in documents.list("p")] == ["document-1"]


def test_chats_read_back_by_their_user_newest_first(kind):
    chats = store(kind, InMemoryChatRepository, DynamoChatRepository)

    def chat(i, user="alice"):
        return KnowledgeChat(
            id=f"chat-{i}",
            project_id="p",
            started_by=user,
            started_at=later(i),
            updated_at=later(i),
            title=f"t{i}",
        )

    for c in (chat(1), chat(2), chat(3, "bob")):
        chats.put(c)

    assert chats.get("p", "chat-2").title == "t2"
    assert [c.id for c in chats.list("p", "alice")] == ["chat-2", "chat-1"]


def test_uploads_read_back_by_project(kind):
    uploads = store(kind, InMemoryUploadRepository, DynamoUploadRepository)
    upload = Upload(
        id="upload-1",
        project_id="p",
        file_name="a.csv",
        key="uploads/p/upload-1/a.csv",
        created_by="alice",
        created_at=AT,
    )
    uploads.put(upload)

    assert uploads.get("p", "upload-1") == upload
    assert uploads.get("q", "upload-1") is None


def test_a_question_written_since_it_was_read_is_refused_the_older_read(kind):
    from knoria_api.artifacts import InMemoryArtifactStore
    from knoria_api.question_store import DynamoQuestionRepository

    questions = (
        InMemoryQuestionRepository()
        if kind == "memory"
        else DynamoQuestionRepository(TABLE, InMemoryArtifactStore())
    )
    questions.put(
        Question(
            id="question-1",
            project_id="p",
            question="q",
            asked_by="alice",
            asked_at=AT,
            status="answered",
        )
    )
    first, second = questions.get("p", "question-1"), questions.get("p", "question-1")
    questions.put(first.model_copy(update={"verified_id": "v"}))
    with pytest.raises(QuestionChanged):
        questions.put(second.model_copy(update={"error": "x"}))
    assert questions.get("p", "question-1").verified_id == "v"


def test_an_overdue_run_is_kept_failed_only_while_it_is_as_it_was_read(kind):
    from knoria_api.analysis_store import (
        AnalysisRun,
        DynamoAnalysisRepository,
        InMemoryAnalysisRepository,
    )

    runs = store(kind, InMemoryAnalysisRepository, DynamoAnalysisRepository)
    running = AnalysisRun(
        id="run-1",
        project_id="p",
        source_id="s",
        catalog_key="k",
        status="running",
        stage="profile",
        budget_bytes=1,
        table_count=1,
        started_at=AT,
    )
    runs.put(running)
    read = runs.get("p", "run-1")
    failed = read.model_copy(update={"status": "failed", "error": "deadline"})
    assert runs.settle_overdue(read, failed) is True
    assert runs.get("p", "run-1").status == "failed"

    # A result that came between the read and the write is not taken back.
    runs.put(running.model_copy(update={"id": "run-2"}))
    read = runs.get("p", "run-2")
    runs.put(read.model_copy(update={"status": "succeeded"}))
    assert runs.settle_overdue(read, read.model_copy(update={"status": "failed"})) is False
    assert runs.get("p", "run-2").status == "succeeded"


def test_an_overdue_document_is_kept_failed_only_while_it_is_as_it_was_read(kind):
    documents = store(kind, InMemoryDocumentRepository, DynamoDocumentRepository)
    processing = Document(
        id="document-1",
        project_id="p",
        name="d.md",
        media_type="text/markdown",
        uploaded_by="alice",
        uploaded_at=AT,
        status="processing",
        started_at=AT,
    )
    documents.put(processing)
    read = documents.get("p", "document-1")
    failed = read.model_copy(update={"status": "failed", "error": "deadline"})
    assert documents.settle_overdue(read, failed) is True
    assert documents.get("p", "document-1").status == "failed"

    # Started again since (a reanalysis): what was read is not what is there.
    documents.put(processing.model_copy(update={"id": "document-2"}))
    read = documents.get("p", "document-2")
    documents.put(read.model_copy(update={"started_at": later(5)}))
    assert documents.settle_overdue(read, read.model_copy(update={"status": "failed"})) is False
    assert documents.get("p", "document-2").status == "processing"
