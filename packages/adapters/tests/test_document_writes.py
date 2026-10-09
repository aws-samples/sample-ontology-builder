"""A document's writes in the table (moto): a put leaves the extraction counter to its
counter, so a record read before a batch was counted does not take the batch back; and an
analysis starts only from the status the request read."""

from datetime import UTC, datetime

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.document_store import DynamoDocumentRepository
from application.documents.document_store import DocumentBusy
from core.documents.model import Document


@pytest.fixture
def documents(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="t",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield DynamoDocumentRepository("t")


def document(status="analyzed") -> Document:
    return Document(
        id="document-1",
        project_id="p",
        name="d.md",
        media_type="text/markdown",
        uploaded_by="alice",
        uploaded_at=datetime(2026, 9, 30, tzinfo=UTC),
        status=status,
    )


def test_a_put_read_before_a_batch_was_counted_does_not_take_it_back(documents):
    documents.put(document("processing"))
    read = documents.get("p", "document-1")
    documents.add_extracted("p", "document-1", 5, 1)
    documents.put(read.model_copy(update={"stage": "resolve"}))  # its extracted is 0

    assert documents.get("p", "document-1").extracted == 5


def test_an_analysis_starts_only_from_the_status_it_was_read_in(documents):
    documents.put(document("analyzed"))
    documents.add_extracted("p", "document-1", 5, 1)
    documents.start(document("processing"), seen="analyzed")

    assert documents.get("p", "document-1").extracted == 0  # counted from zero again
    with pytest.raises(DocumentBusy):
        documents.start(document("processing"), seen="analyzed")


def test_a_document_written_before_its_status_was_beside_it_starts_as_it_is_stored(documents):
    documents.put(document("analyzed"))
    boto3.resource("dynamodb").Table("t").update_item(
        Key={"PK": "PROJECT#p", "SK": "DOCUMENT#document-1"},
        UpdateExpression="REMOVE #s",
        ExpressionAttributeNames={"#s": "status"},
    )
    with pytest.raises(DocumentBusy):
        documents.start(document("processing"), seen="uploaded")
    documents.start(document("processing"), seen="analyzed")


def test_an_analysis_started_again_counts_its_own_batches_from_the_first(documents):
    """Batches are numbered from 1 in every analysis: the last one's counted numbers do
    not stop this one's from being counted."""
    documents.put(document("processing"))
    documents.add_extracted("p", "document-1", 5, 1)
    documents.put(documents.get("p", "document-1").model_copy(update={"status": "analyzed"}))
    documents.start(document("processing"), seen="analyzed")
    documents.add_extracted("p", "document-1", 3, 1)

    assert documents.get("p", "document-1").extracted == 3
