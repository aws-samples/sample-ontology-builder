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
