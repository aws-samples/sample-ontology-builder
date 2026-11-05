"""The operator's file_attach action: a collection of the copies bucket composed into one
upload of the project, recorded with the operator's input bound; another bucket refused."""

from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws

from application.projects.file_attach import OPERATOR_LIMITS

COPIES, LAKE, TABLE = "copies", "lake", "records"


@pytest.fixture
def worker(monkeypatch):
    from knoria_worker import analysis_worker, operator_worker

    for name in ("AWS_PROFILE", "AWS_REGION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        s3 = boto3.client("s3")
        for bucket in (COPIES, LAKE, "elsewhere"):
            s3.create_bucket(
                Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": "ap-northeast-2"}
            )
        boto3.resource("dynamodb").create_table(
            TableName=TABLE,
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        settings = SimpleNamespace(copies_bucket=COPIES, datalake_bucket=LAKE, table_name=TABLE)
        monkeypatch.setattr(analysis_worker, "get_settings", lambda: settings)
        monkeypatch.setattr(analysis_worker, "project_open", lambda project: True)
        yield (
            s3,
            lambda **event: operator_worker.handler(
                {
                    "action": "file_attach",
                    "project_id": "project-1",
                    "created_by": "owner",
                    **event,
                },
                None,
            ),
        )


def test_a_collection_is_composed_into_an_upload_of_the_project(worker):
    from adapters.persistence.csv_import import DynamoUploadRepository

    s3, attach = worker
    s3.put_object(Bucket=COPIES, Key="d1/things.jsonl", Body=b'{"id": 1}')
    s3.put_object(Bucket=COPIES, Key="d2/things.json", Body=b'{"id": 2}\n')
    pieces = [
        {"bucket": COPIES, "key": "d1/things.jsonl", "size": 9},
        {"bucket": COPIES, "key": "d2/things.json", "size": 10},
    ]
    done = attach(name="things.jsonl", pieces=pieces)
    assert done["size"] == 20
    body = s3.get_object(Bucket=LAKE, Key=done["key"])["Body"].read()
    assert body == b'{"id": 1}\n{"id": 2}\n'
    upload = DynamoUploadRepository(TABLE).get("project-1", done["upload_id"])
    assert upload is not None and upload.json_status == ""  # prepared by the preview's path
    assert (upload.file_name, upload.json_input_bytes) == ("things.jsonl", OPERATOR_LIMITS.bytes)


def test_a_piece_outside_the_copies_bucket_is_refused(worker):
    s3, attach = worker
    s3.put_object(Bucket="elsewhere", Key="k.jsonl", Body=b"{}\n")
    done = attach(name="k.jsonl", pieces=[{"bucket": "elsewhere", "key": "k.jsonl", "size": 3}])
    assert done == {"failed": "a collection is composed from the copies bucket alone"}
    assert "Contents" not in s3.list_objects_v2(Bucket=LAKE)
