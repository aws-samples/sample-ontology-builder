"""A document's extracted count adds each batch once in the table too: a batch the state
machine asks again (a Lambda retried, a Map item run twice) is not more segments done."""

from datetime import UTC, datetime

import boto3
from moto import mock_aws

from application.documents.document_store import DynamoDocumentRepository
from core.documents.model import Document


def test_a_batch_counted_twice_in_the_table_is_counted_once(monkeypatch):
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
        documents = DynamoDocumentRepository("t")
        documents.put(
            Document(
                id="document-1",
                project_id="p",
                name="memo.md",
                media_type="text/markdown",
                uploaded_by="alice",
                uploaded_at=datetime.now(UTC),
            )
        )
        for batch in (1, 1, 2):
            documents.add_extracted("p", "document-1", 5, batch)

        assert documents.get("p", "document-1").extracted == 10
