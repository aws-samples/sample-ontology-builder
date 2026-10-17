from datetime import UTC, datetime

import boto3
import pytest
from boto3.dynamodb.conditions import Key
from moto import mock_aws

from adapters.persistence.document_collections import (
    DynamoCollectionReader,
    DynamoCollectionRepository,
)
from adapters.persistence.document_store import DynamoDocumentRepository
from application.documents.collection_store import Collection, CollectionChanged, CollectionImport
from core.documents.model import Document, DocumentSource


@mock_aws
def test_bundle_records_are_separate_from_legacy_document_enumeration_and_conditionally_updated(
    monkeypatch,
):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    boto3.client("dynamodb").create_table(
        TableName="collections",
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[{"AttributeName": key, "AttributeType": "S"} for key in ["PK", "SK"]],
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
    )
    documents = DynamoDocumentRepository("collections")
    now = datetime.now(UTC)
    documents.put(
        Document(
            id="single",
            project_id="p",
            name="a.md",
            media_type="text/markdown",
            uploaded_by="u",
            uploaded_at=now,
        )
    )
    documents.put(
        Document(
            id="bundle-document-123",
            project_id="p",
            name="b.md",
            media_type="text/markdown",
            uploaded_by="u",
            uploaded_at=now,
            source=DocumentSource(collection_id="c", import_id="i", path="b.md"),
        )
    )
    assert {d.id for d in documents.list("p")} == {"single", "bundle-document-123"}
    assert [d.id for d in documents.list("p", standalone=True)] == ["single"]
    assert [
        d.id
        for d in documents.get_many("p", ["single", "bundle-document-123", "missing", "single"])
    ] == [
        "single",
        "bundle-document-123",
    ]
    assert documents.get_many("other-project", ["single", "bundle-document-123"]) == []
    legacy = (
        boto3.resource("dynamodb")
        .Table("collections")
        .query(
            KeyConditionExpression=Key("PK").eq("PROJECT#p") & Key("SK").begins_with("DOCUMENT#")
        )["Items"]
    )
    assert len(legacy) == 1 and legacy[0]["SK"] == "DOCUMENT#single"
    records = DynamoCollectionRepository("collections")
    head = records.put(
        Collection(id="c", project_id="p", name="Guides", created_at=now, created_by="u"), None
    )
    updated = records.put(head.model_copy(update={"active_import": "i"}), head.version)
    with pytest.raises(CollectionChanged):
        records.put(head, head.version)
    item = records.put_import(
        CollectionImport(id="i", collection_id="c", project_id="p", created_at=now, created_by="u"),
        None,
    )
    assert records.get_import("p", "i").version == item.version
    assert records.get("other", "c") is None
    reader = DynamoCollectionReader("collections")
    assert reader.get("p", "c") == updated
    with pytest.raises(PermissionError):
        reader.put(head, head.version)


@mock_aws
def test_repeated_document_reservation_cannot_reset_an_existing_analysis(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    boto3.client("dynamodb").create_table(
        TableName="reservations",
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in ["PK", "SK"]],
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
    )
    repo = DynamoDocumentRepository("reservations")
    doc = Document(
        id="bundle-document-reserved",
        project_id="p",
        name="a.md",
        media_type="text/markdown",
        uploaded_by="u",
        uploaded_at=datetime.now(UTC),
    )
    assert repo.put_new(doc)
    repo.put(doc.model_copy(update={"status": "processing", "started_at": datetime.now(UTC)}))
    assert not repo.put_new(doc)
    assert repo.get("p", doc.id).status == "processing"


@mock_aws
def test_large_membership_is_paged_and_partial_or_conflicting_writes_keep_previous_head(
    monkeypatch,
):
    import json

    from application.documents.collection_serialization import HEAD_BYTES, PART_BYTES

    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    boto3.client("dynamodb").create_table(
        TableName="large-collections",
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in ("PK", "SK")],
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
    )
    repo = DynamoCollectionRepository("large-collections")
    head = Collection(
        id="c",
        project_id="p",
        name="Repeated failed imports",
        created_by="u",
        created_at=datetime.now(UTC),
        retained_document_ids=[f"bundle-document-{i:028x}" for i in range(9000)],
    )
    assert len(head.model_dump_json().encode()) > 400 * 1024
    saved = repo.put(head, None)
    rows = repo.table.query(KeyConditionExpression=Key("PK").eq("PROJECT#p"))["Items"]
    physical = next(r for r in rows if r["SK"] == "DOC_COLLECTION#c")
    assert len(physical["body"].encode()) < HEAD_BYTES
    # A pre-pagination reader must reject the format instead of seeing empty membership.
    with pytest.raises(ValueError):
        Collection.model_validate_json(physical["body"])
    parts = [r for r in rows if r["SK"].startswith("DOC_COLLECTION_PART#")]
    assert len(parts) >= 10
    assert all(len(r["body"].encode()) <= PART_BYTES for r in parts)
    reader = DynamoCollectionReader("large-collections")
    assert reader.get("p", "c") == saved
    assert reader.list("p") == [saved]
    assert reader.get("other", "c") is None
    with pytest.raises(CollectionChanged):
        repo.put(
            head.model_copy(update={"retained_document_ids": head.retained_document_ids[1:]}), None
        )
    assert reader.get("p", "c") == saved
    original_put = repo.table.put_item
    calls = 0

    def interrupted(**kwargs):
        nonlocal calls
        if kwargs["Item"]["SK"].startswith("DOC_COLLECTION_PART#"):
            calls += 1
            if calls == 2:
                raise RuntimeError("storage interrupted before all pages were written")
        return original_put(**kwargs)

    monkeypatch.setattr(repo.table, "put_item", interrupted)
    with pytest.raises(RuntimeError, match="interrupted"):
        repo.put(
            saved.model_copy(
                update={
                    "retained_document_ids": [
                        f"bundle-document-{i:028x}" for i in range(9000, 18000)
                    ]
                }
            ),
            saved.version,
        )
    assert DynamoCollectionReader("large-collections").get("p", "c") == saved
    root = json.loads(physical["body"])["_parts"]["retained_document_ids"]["root"]
    repo.table.delete_item(Key={"PK": "PROJECT#p", "SK": "DOC_COLLECTION_PART#" + root})
    with pytest.raises(CollectionChanged, match="unavailable"):
        DynamoCollectionReader("large-collections").get("p", "c")
