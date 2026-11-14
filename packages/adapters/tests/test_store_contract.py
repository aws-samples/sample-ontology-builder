"""Each store's in-memory stand-in behaves as its DynamoDB store (on moto): the same
reads for the same writes. The API's tests run on the stand-ins, so a difference here is
a behaviour the tests would pass and the deployed app would not have."""

from datetime import UTC, datetime, timedelta

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.change_store import DynamoChangeRepository
from adapters.persistence.chat_store import DynamoChatRepository
from adapters.persistence.csv_import import DynamoUploadRepository
from adapters.persistence.document_store import DynamoDocumentRepository
from adapters.persistence.question_store import DynamoConversationRepository
from adapters.persistence.source_store import DynamoSourceRepository
from adapters.persistence.verified_store import DynamoVerifiedRepository
from application.documents.document_store import InMemoryDocumentRepository
from application.knowledge.change_store import ChangeSet, InMemoryChangeRepository
from application.knowledge.chat_store import InMemoryChatRepository, KnowledgeChat
from application.projects.csv_import import InMemoryUploadRepository
from application.projects.csv_warehouse import Upload
from application.projects.source_store import InMemorySourceRepository, Source
from application.questions.question_store import (
    Conversation,
    InMemoryConversationRepository,
    InMemoryQuestionRepository,
    Question,
    QuestionChanged,
)
from application.questions.verified_store import InMemoryVerifiedRepository, VerifiedQuery
from core.documents.model import Document
from core.sources.athena_glue import AthenaGlueConfig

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


def test_mcp_grants_are_bound_to_owner_and_project_set(kind):
    from adapters.persistence.mcp_connections import DynamoMcpGrantStore
    from application.mcp_connections import InMemoryMcpGrantStore, McpConnectionGrant

    grants = store(kind, InMemoryMcpGrantStore, DynamoMcpGrantStore)
    first = McpConnectionGrant(
        client_id="client-a", owner="alice", project_ids=["a", "b"], created_at=AT
    )
    assert grants.put_if_absent(first)
    assert grants.find("alice", ["b", "a"]) == first
    assert grants.find("bob", ["a", "b"]) is None
    assert grants.find("alice", ["a"]) is None
    assert not grants.put_if_absent(first.model_copy(update={"client_id": "client-duplicate"}))
    assert grants.get("client-duplicate") is None
    assert grants.get("client-a") == first


def test_mcp_grant_capacity_is_atomic_and_existing_scopes_remain_reusable(kind, monkeypatch):
    from adapters.persistence import mcp_connections as dynamo
    from application import mcp_connections as memory
    from application.refusals import Refused

    monkeypatch.setattr(memory, "MAX_SCOPED_CONNECTIONS", 1)
    monkeypatch.setattr(dynamo, "MAX_SCOPED_CONNECTIONS", 1)
    grants = store(kind, memory.InMemoryMcpGrantStore, dynamo.DynamoMcpGrantStore)
    first = memory.McpConnectionGrant(
        client_id="first", owner="alice", project_ids=["a"], created_at=AT
    )
    assert grants.put_if_absent(first)
    assert not grants.put_if_absent(first.model_copy(update={"client_id": "duplicate"}))
    with pytest.raises(Refused):
        grants.put_if_absent(first.model_copy(update={"client_id": "second", "project_ids": ["b"]}))
    assert grants.get("second") is None
    assert grants.find("alice", ["b"]) is None
    assert grants.find("alice", ["a"]) == first
    assert grants.put_if_absent(first.model_copy(update={"client_id": "bob", "owner": "bob"}))


def test_mcp_grants_are_listed_by_owner_and_revoked_only_by_their_owner(kind):
    from adapters.persistence.mcp_connections import DynamoMcpGrantStore
    from application.mcp_connections import InMemoryMcpGrantStore, McpConnectionGrant

    grants = store(kind, InMemoryMcpGrantStore, DynamoMcpGrantStore)
    first = McpConnectionGrant(
        client_id="client-a", owner="alice", project_ids=["a"], created_at=AT
    )
    second = first.model_copy(
        update={"client_id": "client-b", "project_ids": ["a", "b"], "created_at": later(1)}
    )
    bobs = first.model_copy(update={"client_id": "client-bob", "owner": "bob"})
    for grant in [second, first, bobs]:
        assert grants.put_if_absent(grant)
    assert [owned.grant for owned in grants.owned("alice")] == [first, second]
    assert [owned.revoked_at for owned in grants.owned("alice")] == [None, None]
    assert grants.used("alice") == 2 and grants.used("bob") == 1
    # Another person's client, or one never made, is refused as the same nothing.
    assert not grants.revoke("bob", "client-a", later(2))
    assert not grants.revoke("alice", "client-missing", later(2))
    assert grants.get("client-a") == first
    assert not grants.revoking("bob", "client-a")

    assert grants.revoke("alice", "client-a", later(2))
    assert grants.get("client-a") is None
    assert grants.find("alice", ["a"]) is None
    assert grants.used("alice") == 1
    assert grants.revoking("alice", "client-a")
    assert [(o.grant, o.revoked_at) for o in grants.owned("alice")] == [
        (first, later(2)),
        (second, None),
    ]
    assert not grants.revoke("alice", "client-a", later(3))
    grants.forget("alice", "client-a")
    grants.forget("alice", "client-a")
    # Only a revoked entry is forgotten: a live one stays listed.
    grants.forget("alice", "client-b")
    assert not grants.revoking("alice", "client-a")
    assert [owned.grant for owned in grants.owned("alice")] == [second]
    assert [owned.grant for owned in grants.owned("bob")] == [bobs]
    # The scope is free again: the same projects make a new grant within the count.
    again = first.model_copy(update={"client_id": "client-a2", "created_at": later(4)})
    assert grants.put_if_absent(again)
    assert grants.find("alice", ["a"]) == again
    assert grants.used("alice") == 2


def test_revoking_frees_capacity_at_the_limit(kind, monkeypatch):
    from adapters.persistence import mcp_connections as dynamo
    from application import mcp_connections as memory
    from application.refusals import Refused

    monkeypatch.setattr(memory, "MAX_SCOPED_CONNECTIONS", 1)
    monkeypatch.setattr(dynamo, "MAX_SCOPED_CONNECTIONS", 1)
    grants = store(kind, memory.InMemoryMcpGrantStore, dynamo.DynamoMcpGrantStore)
    first = memory.McpConnectionGrant(
        client_id="first", owner="alice", project_ids=["a"], created_at=AT
    )
    assert grants.put_if_absent(first)
    second = first.model_copy(update={"client_id": "second", "project_ids": ["b"]})
    with pytest.raises(Refused):
        grants.put_if_absent(second)
    assert grants.revoke("alice", "first", later(1))
    assert grants.put_if_absent(second)


# Only the DynamoDB store had grants before their owner's listing entries existed.
@pytest.mark.parametrize("kind", ["dynamo"], indirect=True)
def test_grants_made_before_owner_listing_are_indexed_once_and_never_after_a_revoke(kind):
    from adapters.persistence.mcp_connections import DynamoMcpGrantStore, index_owners
    from application.mcp_connections import McpConnectionGrant

    grants = DynamoMcpGrantStore(TABLE)
    old = McpConnectionGrant(client_id="old", owner="alice", project_ids=["a"], created_at=AT)
    gone = old.model_copy(update={"client_id": "gone", "project_ids": ["b"]})
    new = old.model_copy(update={"client_id": "new", "project_ids": ["c"]})
    for grant in [old, gone, new]:
        assert grants.put_if_absent(grant)
    # As the release before wrote them: no listing entry.
    for grant in [old, gone]:
        grants.table.delete_item(Key={"PK": "MCP_OWNER#alice", "SK": f"CLIENT#{grant.client_id}"})
    assert [o.grant for o in grants.owned("alice")] == [new]
    scanned = grants.table.scan()["Items"]
    assert index_owners(grants.table, scanned, apply=False) == {"unlisted": 2}
    assert [o.grant for o in grants.owned("alice")] == [new]
    # A revoke after the scan read the items: its grant is not listed again.
    assert grants.revoke("alice", "gone", later(1))
    grants.forget("alice", "gone")
    assert index_owners(grants.table, scanned, apply=True) == {"unlisted": 1}
    assert sorted(o.grant.client_id for o in grants.owned("alice")) == ["new", "old"]
    assert index_owners(grants.table, grants.table.scan()["Items"], apply=True) == {"unlisted": 0}


@pytest.mark.parametrize("kind", ["dynamo"], indirect=True)
def test_a_grant_made_before_owner_listing_can_be_revoked(kind):
    from adapters.persistence.mcp_connections import DynamoMcpGrantStore
    from application.mcp_connections import McpConnectionGrant

    grants = DynamoMcpGrantStore(TABLE)
    old = McpConnectionGrant(client_id="old", owner="alice", project_ids=["a"], created_at=AT)
    assert grants.put_if_absent(old)
    grants.table.delete_item(Key={"PK": "MCP_OWNER#alice", "SK": "CLIENT#old"})
    assert grants.revoke("alice", "old", later(1))
    assert grants.get("old") is None and grants.used("alice") == 0
    assert grants.revoking("alice", "old")
    grants.forget("alice", "old")
    assert grants.owned("alice") == []


def later(minutes: int) -> datetime:
    return AT + timedelta(minutes=minutes)


def test_publication_jobs_are_separate_scoped_records_and_keep_the_latest(kind):
    from adapters.persistence.publication_jobs import DynamoPublicationJobs
    from application.analysis.republish import MemoryPublicationJobs, PublicationJob, job_prefix

    jobs = store(kind, MemoryPublicationJobs, DynamoPublicationJobs)
    first = PublicationJob(
        id=job_prefix(2) + "001",
        project_id="p",
        candidate=2,
        base_version=3,
        run_id="analysis-1",
        source_id="source-1",
        by="editor",
        created_at=AT,
    )
    second = first.model_copy(update={"id": job_prefix(2) + "002"})
    jobs.put(first)
    jobs.put(second)
    jobs.put(first.model_copy(update={"status": "failed", "error": "republish.failed"}))
    assert jobs.latest("p", 2).id == second.id
    assert jobs.get("p", first.id).status == "failed"
    assert jobs.get("other", first.id) is None
    assert jobs.latest("other", 2) is None
    assert jobs.latest("p", 3) is None


def source_stores(kind):
    from adapters.persistence.document_collections import DynamoCollectionRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.documents.collection_store import InMemoryCollectionRepository
    from application.knowledge.knowledge_store import InMemoryKnowledgeRepository

    documents = store(kind, InMemoryDocumentRepository, DynamoDocumentRepository)
    knowledge = store(kind, InMemoryKnowledgeRepository, DynamoKnowledgeRepository)
    collections = store(kind, InMemoryCollectionRepository, DynamoCollectionRepository)
    if kind == "memory":
        documents.source_epoch = knowledge.source_epoch
        collections.source_epoch = knowledge.source_epoch
    return documents, knowledge, collections


def evidence_version(revision):
    from application.knowledge.knowledge_store import KnowledgeVersion

    return KnowledgeVersion(
        project_id="p",
        version=1,
        created_at=AT,
        origin="change:test",
        applied="approved",
        snapshot_key="snapshot",
        ontology_key="ontology",
        mapping_key="mapping",
        tables=0,
        joins=0,
        metrics=0,
        valid_metrics=0,
        source_revision=revision,
    )


def test_rejection_is_atomic_scoped_and_can_be_cleared_without_erasing_history(kind):
    from application.knowledge.change_store import ChangeBusy, ReviewRejection, new_change_set

    _, knowledge, _ = source_stores(kind)
    changes = store(kind, InMemoryChangeRepository, DynamoChangeRepository)
    if kind == "memory":
        changes._knowledge = knowledge
    change = new_change_set("p", [], title="Definition", author="alice", base_version=0).model_copy(
        update={"review_key": "a" * 64, "review_scope": "document:d", "review_sources": "b" * 64}
    )
    changes.put(change)
    claim = changes.claim("p", change.id)
    decision = ReviewRejection(
        project_id="p",
        scope=change.review_scope,
        key=change.review_key,
        change_id=change.id,
        title=change.title,
        reason="Incorrect",
        by="alice",
        at=AT,
        knowledge_version=0,
        source_revision=0,
    )
    changes.put(
        change.model_copy(update={"status": "discarded", "rejection": decision}), claimed=claim
    )
    assert changes.rejected("p", "document:d", [decision.key])[decision.key].reason == "Incorrect"
    assert changes.rejected("q", "document:d", [decision.key]) == {}
    assert changes.rejected("p", "document:other", [decision.key]) == {}
    assert len(changes.rejections("p")[0]) == 1
    assert changes.rejections("p", scope="document:d")[0] == [decision]
    assert changes.rejections("p", scope="document:other")[0] == []
    assert changes.get_many("p", [change.id, "missing"])[change.id].rejection == decision
    assert changes.get_many("other", [change.id]) == {}
    with pytest.raises(ChangeBusy):
        changes.forget_rejection("p", decision.scope, decision.key, "outdated-decision")
    changes.forget_rejection("p", decision.scope, decision.key, change.id)
    assert changes.rejected("p", decision.scope, [decision.key]) == {}
    assert changes.get("p", change.id).rejection.reason == "Incorrect"
    assert changes.get("p", change.id).status == "discarded"


@pytest.mark.parametrize("moved", ["knowledge", "source"])
def test_changed_premises_do_not_partially_discard_or_install_rejection(kind, moved):
    from application.knowledge.change_store import ChangeBusy, ReviewRejection, new_change_set

    documents, knowledge, _ = source_stores(kind)
    changes = store(kind, InMemoryChangeRepository, DynamoChangeRepository)
    if kind == "memory":
        changes._knowledge = knowledge
    change = new_change_set("p", [], title="Definition", author="alice", base_version=0).model_copy(
        update={"review_key": "c" * 64, "review_scope": "document:d", "review_sources": "d" * 64}
    )
    changes.put(change)
    claim = changes.claim("p", change.id)
    if moved == "knowledge":
        version = evidence_version(0)
        knowledge.claim(version)
        knowledge.activate(version, None)
    else:
        document = Document(
            id="d",
            project_id="p",
            name="d.md",
            media_type="text/markdown",
            uploaded_by="u",
            uploaded_at=AT,
            status="analyzed",
        )
        documents.put(document)
        documents.withdraw(document)
    decision = ReviewRejection(
        project_id="p",
        scope=change.review_scope,
        key=change.review_key,
        change_id=change.id,
        title=change.title,
        reason="No",
        by="alice",
        at=AT,
        knowledge_version=0,
        source_revision=0,
    )
    with pytest.raises(ChangeBusy):
        changes.put(
            change.model_copy(update={"status": "discarded", "rejection": decision}), claimed=claim
        )
    assert changes.get("p", change.id).status == "pending"
    assert changes.rejected("p", decision.scope, [decision.key]) == {}


def test_document_withdrawal_is_atomic_with_source_revision_and_cannot_be_resurrected(kind):
    from application.documents.document_store import DocumentBusy
    from application.knowledge.knowledge_store import VersionConflict

    documents, knowledge, _ = source_stores(kind)
    document = Document(
        id="d",
        project_id="p",
        name="d.md",
        media_type="text/markdown",
        uploaded_by="u",
        uploaded_at=AT,
        status="analyzed",
        analysis_version=1,
    )
    documents.put(document)
    version = evidence_version(knowledge.source_revision("p"))
    knowledge.claim(version)
    documents.withdraw(document)
    assert documents.get("p", "d") is None
    assert not documents.list("p")
    assert documents.withdrawn("p", "d") == document
    assert knowledge.source_revision("p") == 1
    with pytest.raises(VersionConflict):
        knowledge.activate(version, None)
    assert knowledge.pointer("p") is None
    documents.withdraw(document)
    assert knowledge.source_revision("p") == 1
    assert not documents.put_new(document)
    with pytest.raises(DocumentBusy):
        documents.put(document)
    with pytest.raises(DocumentBusy):
        documents.start(document, "analyzed", expected=document)
    assert not documents.put_if_current(document)
    documents.add_extracted("p", "d", 1, 8)
    documents.add_extracted("p", "d", 1, 9, expected=document)
    assert documents.get("p", "d") is None
    assert documents.withdrawn("p", "d").extracted == document.extracted
    if kind == "dynamo":
        table = boto3.resource("dynamodb").Table(TABLE)
        assert "Item" not in table.get_item(Key={"PK": "PROJECT#p", "SK": "DOCUMENT#d"})
        assert "Item" in table.get_item(Key={"PK": "PROJECT#p", "SK": "WITHDRAWN_DOCUMENT#d"})


def test_collection_cas_and_source_revision_change_together(kind):
    from application.documents.collection_store import Collection, CollectionChanged
    from application.knowledge.knowledge_store import VersionConflict

    _, knowledge, collections = source_stores(kind)
    head = collections.put(
        Collection(
            id="c", project_id="p", name="c", created_at=AT, created_by="u", document_ids=["d"]
        ),
        None,
    )
    version = evidence_version(knowledge.source_revision("p"))
    knowledge.claim(version)
    collections.put(head.model_copy(update={"document_ids": []}), head.version)
    assert knowledge.source_revision("p") == 2
    with pytest.raises(VersionConflict):
        knowledge.activate(version, None)
    with pytest.raises(CollectionChanged):
        collections.put(head, head.version)
    assert knowledge.source_revision("p") == 2
    assert collections.get("p", "c").document_ids == []


def test_stale_document_deletion_never_withdraws_a_new_analysis_attempt(kind):
    from application.documents.document_queue import queued
    from application.documents.document_store import DocumentBusy
    from core.documents.model import DocumentKnowledgeBasis

    documents, knowledge, _ = source_stores(kind)
    document = Document(
        id="d",
        project_id="p",
        name="d.md",
        media_type="text/markdown",
        uploaded_by="u",
        uploaded_at=AT,
        status="analyzed",
        analysis_version=1,
    )
    documents.put(document)
    attempt = queued(document, 1, knowledge_basis=DocumentKnowledgeBasis())
    documents.start(attempt, "analyzed", expected=document)
    with pytest.raises(DocumentBusy):
        documents.withdraw(document)
    assert knowledge.source_revision("p") == 0
    assert documents.get("p", "d").status == "processing"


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
    assert [c.id for c in changes.history("p", 50)[0]] == ["change-2", "change-1"]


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


def test_renamed_conversation_survives_stale_activity_writes(kind):
    conversations = store(kind, InMemoryConversationRepository, DynamoConversationRepository)
    original = Conversation(
        id="c",
        project_id="p",
        title="Original",
        created_by="alice",
        created_at=AT,
        updated_at=AT,
    )
    conversations.put(original)
    renamed = conversations.rename("p", "c", "Chosen name")
    assert renamed.title == "Chosen name"
    assert renamed.updated_at == AT
    conversations.put(original.model_copy(update={"updated_at": later(9)}))
    assert conversations.get("p", "c").title == "Chosen name"
    assert conversations.of_user("p", "alice")[0].title == "Chosen name"
    assert conversations.rename("p", "missing", "No recreation") is None
    assert conversations.get("p", "missing") is None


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
    from adapters.persistence.question_store import DynamoQuestionRepository
    from application.artifacts import InMemoryArtifactStore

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
    from adapters.persistence.analysis_store import DynamoAnalysisRepository
    from application.analysis.analysis_store import AnalysisRun, InMemoryAnalysisRepository
    from application.artifacts import InMemoryArtifactStore

    runs = store(
        kind,
        InMemoryAnalysisRepository,
        lambda table: DynamoAnalysisRepository(table, InMemoryArtifactStore()),
    )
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


def test_document_start_cannot_reuse_a_version_after_a_processing_failed_cycle(kind):
    from application.documents.document_queue import queued
    from application.documents.document_store import DocumentBusy
    from core.documents.model import DocumentKnowledgeBasis

    documents = store(kind, InMemoryDocumentRepository, DynamoDocumentRepository)
    stale = Document(
        id="document-1",
        project_id="p",
        name="d.md",
        media_type="text/markdown",
        uploaded_by="alice",
        uploaded_at=AT,
        status="failed",
    )
    documents.put(stale)
    first = queued(stale, 1, later(1), knowledge_basis=DocumentKnowledgeBasis(version=1))
    documents.start(first, stale.status, expected=stale)
    failed = first.model_copy(update={"status": "failed"})
    documents.put(failed)
    attempted = queued(stale, 2, later(2), knowledge_basis=DocumentKnowledgeBasis(version=2))
    with pytest.raises(DocumentBusy):
        documents.start(attempted, stale.status, expected=stale)
    current = documents.get("p", stale.id)
    assert current.processing_version == 1 and current.knowledge_basis.version == 1
    fresh = queued(current, 3, later(3), knowledge_basis=DocumentKnowledgeBasis(version=2))
    documents.start(fresh, current.status, expected=current)
    assert documents.get("p", stale.id).processing_version == 2


def _change(i: int, author: str = "alice", status: str = "pending", project: str = "p"):
    return ChangeSet(
        id=f"change-{i}",
        project_id=project,
        title=f"t{i}",
        changes=[],
        status=status,
        author=author,
        created_at=later(i),
        base_version=1,
    )


def test_a_person_s_pending_change_sets_are_read_alone_and_a_decided_one_leaves(kind):
    changes = store(kind, InMemoryChangeRepository, DynamoChangeRepository)
    for c in (_change(1), _change(2, "bob"), _change(3, status="applied"), _change(4, project="q")):
        changes.put(c)
    changes.put(_change(5))

    assert [c.id for c in changes.pending_by("p", "alice")] == ["change-5", "change-1"]
    changes.put(_change(1).model_copy(update={"status": "discarded"}))  # decided
    assert [c.id for c in changes.pending_by("p", "alice")] == ["change-5"]
    assert [c.id for c in changes.pending_by("p", "bob")] == ["change-2"]
    assert changes.pending_by("q", "bob") == []


def test_the_index_s_two_readers_never_see_each_other_s_items():
    """GSI1 holds a person's projects (USER#) and their pending change sets (PENDING#):
    neither read finds the other's."""
    import boto3
    from moto import mock_aws

    from adapters.persistence.repository import DynamoProjectRepository
    from application.projects.repository import Project

    with mock_aws():
        boto3.setup_default_session(region_name="ap-northeast-2")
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
        projects = DynamoProjectRepository(TABLE)
        projects.create(
            Project(id="p", name="P", description="", created_at=AT, updated_at=AT), "alice"
        )
        changes = DynamoChangeRepository(TABLE)
        changes.put(_change(1))

        assert [p.id for p, _ in projects.list_for("alice")] == ["p"]
        assert [c.id for c in changes.pending_by("p", "alice")] == ["change-1"]
        index = boto3.resource("dynamodb").Table(TABLE)
        users = index.query(
            IndexName="GSI1",
            KeyConditionExpression="GSI1PK = :k",
            ExpressionAttributeValues={":k": "USER#alice"},
        )["Items"]
        assert users and not [i for i in users if i["SK"].startswith("CHANGE#")]
        pending = index.query(
            IndexName="GSI1",
            KeyConditionExpression="GSI1PK = :k",
            ExpressionAttributeValues={":k": "PENDING#p"},
        )["Items"]
        assert [i["SK"] for i in pending] == ["CHANGE#change-1"]


@pytest.mark.parametrize("kind", ["dynamo"], indirect=True)  # the index is DynamoDB's
def test_pending_change_sets_written_before_the_index_are_given_their_entry_once(kind):
    import boto3

    from adapters.persistence.change_store import index_pending

    table = boto3.resource("dynamodb").Table(TABLE)
    changes = DynamoChangeRepository(TABLE)
    for c in (_change(1), _change(2, status="applied"), _change(3, "bob")):
        changes.put(c)
    for sk in ("CHANGE#change-1", "CHANGE#change-3"):  # as a release before the index wrote them
        table.update_item(
            Key={"PK": "PROJECT#p", "SK": sk}, UpdateExpression="REMOVE GSI1PK, GSI1SK"
        )
    assert changes.pending_by("p", "alice") == []

    assert index_pending(table, "p", apply=False) == {"pending": 2}
    assert changes.pending_by("p", "alice") == []  # counted, not written
    assert index_pending(table, "p", apply=True) == {"pending": 2}
    assert [c.id for c in changes.pending_by("p", "alice")] == ["change-1"]
    assert [c.id for c in changes.pending_by("p", "bob")] == ["change-3"]
    assert index_pending(table, "p", apply=True) == {"pending": 0}  # again: nothing left


def test_the_project_s_pending_sets_are_read_by_their_entry_and_the_history_by_pages(kind):
    changes = store(kind, InMemoryChangeRepository, DynamoChangeRepository)
    for i, author in enumerate(["alice", "bob", "alice", "carol"], start=1):
        changes.put(_change(i, author))
    changes.put(_change(3, "alice").model_copy(update={"status": "applied"}))  # decided

    assert [c.id for c in changes.pending("p")] == ["change-4", "change-2", "change-1"]
    assert [c.id for c in changes.pending_by("p", "alice")] == ["change-1"]

    first, following = changes.history("p", 2)
    assert [c.id for c in first] == ["change-4", "change-3"] and following == "change-3"
    second, _ = changes.history("p", 2, before=following)
    assert [c.id for c in second] == ["change-2", "change-1"]
    assert changes.history("p", 2, before="change-1") == ([], None)


def deletion_stores(kind):
    """A conversation's stores and its deletion's, and the folders the deletion erased."""
    from adapters.persistence.agent_store import DynamoTurnRepository
    from adapters.persistence.conversation_deletion import DynamoConversationDeletions
    from adapters.persistence.question_store import DynamoQuestionRepository
    from application.artifacts import InMemoryArtifactStore
    from application.questions.agent_store import InMemoryTurnRepository
    from application.questions.conversation_deletion import InMemoryConversationDeletions

    erased: list[str] = []
    if kind == "memory":
        conversations = InMemoryConversationRepository()
        questions = InMemoryQuestionRepository()
        turns = InMemoryTurnRepository()
        deletions = InMemoryConversationDeletions(conversations, questions, turns)
    else:
        conversations = DynamoConversationRepository(TABLE)
        questions = DynamoQuestionRepository(TABLE, InMemoryArtifactStore())
        turns = DynamoTurnRepository(TABLE)
        deletions = DynamoConversationDeletions(TABLE, erased.append)
    return conversations, questions, turns, deletions, erased


@pytest.mark.parametrize("renamed", [False, True])
def test_a_conversation_hidden_is_listed_nowhere_and_its_records_go_once(kind, renamed):
    from application.questions.agent_models import AgentTurn
    from application.questions.conversation_deletion import (
        ConversationChanged,
        ConversationKept,
        DeletedConversation,
    )
    from application.questions.question_store import AnsweredScope

    conversations, questions, turns, deletions, erased = deletion_stores(kind)
    held = Conversation(
        id="conversation-1",
        project_id="p",
        title="t",
        created_by="alice",
        created_at=AT,
        updated_at=AT,
    )
    conversations.put(held)
    if renamed:
        held = conversations.rename("p", held.id, "Renamed conversation")

    def question(i: int, conversation_id: str = held.id) -> Question:
        return Question(
            id=f"question-{i}",
            project_id="p",
            conversation_id=conversation_id,
            question="q",
            asked_by="alice",
            asked_at=later(i),
            status="answered",
        )

    questions.put(question(1))
    questions.put(question(2))
    agent = turns.create(
        AgentTurn(
            id="question-3",
            project_id="p",
            user="alice",
            request_id="request-1",
            conversation_id=held.id,
            question="q",
            model_id="m",
            created_at=AT,
            deadline=later(15),
            scope=AnsweredScope(),
            status="completed",
        )
    )
    tombstone = DeletedConversation(
        conversation=held,
        question_ids=["question-1"],
        deleted_by="alice",
        deleted_at=AT,
        kept=ConversationKept(questions=["question-2"]),
    )
    # Read before a question was asked in it: refused, the conversation listed still.
    with pytest.raises(ConversationChanged):
        deletions.hide(
            tombstone.model_copy(
                update={"conversation": held.model_copy(update={"updated_at": later(1)})}
            )
        )
    assert [c.id for c in conversations.of_user("p", "alice")] == [held.id]
    assert deletions.deleted("p", held.id) is None

    hidden = deletions.hide(tombstone)
    # The question ids the record held are the tombstone's too.
    assert set(hidden.question_ids) >= {"question-1"}
    assert conversations.get("p", held.id) is None
    assert conversations.rename("p", held.id, "Cannot restore") is None
    assert conversations.of_user("p", "alice") == []
    assert deletions.deleted("p", held.id) == hidden
    assert deletions.hide(tombstone) == hidden  # hidden already: as it is

    assert deletions.drop_question("p", "question-1", held.id) is True
    assert deletions.drop_question("p", "question-1", held.id) is False
    assert deletions.drop_question("p", "question-2", "conversation-other") is False
    assert questions.get("p", "question-1") is None
    assert questions.get("p", "question-2") is not None
    deletions.drop_turn(agent)
    deletions.drop_turn(agent)
    assert turns.get("p", agent.id) is None
    assert turns.requested("p", "alice", "request-1") is None
    assert turns.list("p", held.id, "alice") == []

    deletions.finish(hidden)
    done = deletions.deleted("p", held.id)
    assert done is not None and done.finished_at is not None
    assert done.model_copy(update={"finished_at": None}) == hidden
    if kind == "dynamo":
        # The body folder of the question deleted, not of the one kept.
        assert erased == ["projects/p/questions/question-1/"]


def test_a_web_source_is_written_with_its_revision_checked(kind):
    from adapters.persistence.web_sources import DynamoWebSources
    from application.documents.web_store import (
        Caps,
        InMemoryWebSources,
        WebSource,
        WebSourceChanged,
    )

    sources = store(kind, InMemoryWebSources, DynamoWebSources)
    first = sources.put(
        WebSource(
            id="w", project_id="p", start_url="https://d.example/", created_at=AT, created_by="u"
        ),
        None,
    )
    assert first.version == 1
    with pytest.raises(WebSourceChanged):
        sources.put(first, None)
    second = sources.put(
        first.model_copy(update={"phase": "crawling", "caps": Caps(pages=10)}), first.version
    )
    with pytest.raises(WebSourceChanged):
        sources.put(first, first.version)
    assert sources.get("p", "w") == second and sources.get("p", "x") is None
    assert [s.id for s in sources.list("p")] == ["w"] and sources.list("q") == []


def test_an_import_s_spend_is_added_to_and_read_back(kind):
    from adapters.persistence.import_spend import DynamoImportSpend
    from application.documents.import_spend import InMemoryImportSpend

    spend = store(kind, InMemoryImportSpend, DynamoImportSpend)
    assert spend.get("p", "i") == 0.0
    spend.add("p", "i", 0.25)
    spend.add("p", "i", 1.5)
    assert spend.get("p", "i") == pytest.approx(1.75) and spend.get("p", "j") == 0.0
