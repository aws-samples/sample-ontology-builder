import io
from datetime import UTC, datetime

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.csv_import import DynamoUploadRepository
from adapters.persistence.source_store import DynamoSourceRepository
from adapters.warehouse.csv_warehouse import AwsCsvWarehouse
from application.projects.csv_warehouse import Upload
from application.projects.json_import import queued
from application.projects.source_store import CsvConfig, FileConfig, Source, SourceChanged
from core.analysis.athena import AthenaTarget


@pytest.fixture
def aws():
    with mock_aws():
        dynamo = boto3.resource("dynamodb")
        dynamo.create_table(
            TableName="files",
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
        yield


def upload():
    return Upload(
        id="upload-one",
        project_id="project-one",
        file_name="rows.json",
        key="uploads/project-one/upload-one/rows.json",
        created_by="editor",
        created_at=datetime.now(UTC),
    )


def test_dynamo_preparation_has_one_worker_and_one_owner(aws):
    first, other = DynamoUploadRepository("files"), DynamoUploadRepository("files")
    original = upload()
    first.put(original)
    pending, competing = queued(original), queued(original)
    assert first.claim_json(pending)
    assert not other.claim_json(competing)
    begun = other.start_json(original.project_id, original.id, pending.json_token)
    assert begun is not None
    assert first.start_json(original.project_id, original.id, pending.json_token) is None
    done = begun.model_copy(update={"json_status": "ready"})
    assert first.finish_json(done)
    assert not other.finish_json(begun.model_copy(update={"json_status": "failed"}))
    assert first.own_json(done, "source-a")
    assert not other.own_json(done, "source-b")
    first.release_json(done, "source-b")
    assert other.get(original.project_id, original.id).json_owner == "source-a"
    first.release_json(done, "source-a")
    assert other.own_json(done, "source-b")


def test_dynamo_file_revision_blocks_stale_updates_and_legacy_downgrades(aws):
    repo = DynamoSourceRepository("files")
    now = datetime.now(UTC)
    old = Source(
        id="source-a",
        project_id="project-a",
        name="old",
        kind="csv_upload",
        config=CsvConfig(glue_database="knoria_source_a", tables=[]),
        created_at=now,
        updated_at=now,
    )
    repo.put(old)
    promoted = old.model_copy(
        update={
            "kind": "file_upload",
            "config": FileConfig(format_version=1, glue_database="knoria_source_a", tables=[]),
        }
    )
    repo.put(promoted)
    assert promoted.config.revision == 1
    stale = repo.get(old.project_id, old.id)
    repo.put(promoted.model_copy(update={"name": "new"}))
    with pytest.raises(SourceChanged):
        repo.put(stale)
    with pytest.raises(SourceChanged):
        repo.put(old)
    assert repo.get(old.project_id, old.id).name == "new"


def test_versioned_json_reads_are_pinned_and_cleanup_erases_all_versions(aws):
    s3 = boto3.client("s3")
    region = boto3.session.Session().region_name
    s3.create_bucket(
        Bucket="json-files",
        **(
            {"CreateBucketConfiguration": {"LocationConstraint": region}}
            if region != "us-east-1"
            else {}
        ),
    )
    s3.put_bucket_versioning(Bucket="json-files", VersioningConfiguration={"Status": "Enabled"})
    warehouse = AwsCsvWarehouse(
        "json-files", AthenaTarget(workgroup="test", output_location="s3://json-files/results/")
    )
    key = "json-prepared/project-one/data.jsonl"
    warehouse.put_file(key, io.BytesIO(b'{"a":1}\n'))
    original = warehouse.object_version(key)
    warehouse.put_file(key, io.BytesIO(b'{"a":2}\n'))
    with warehouse.open_object(key, original) as stream:
        assert stream.read() == b'{"a":1}\n'
    warehouse.delete_prefix("json-prepared/project-one/")
    versions = s3.list_object_versions(Bucket="json-files", Prefix="json-prepared/project-one/")
    assert not versions.get("Versions") and not versions.get("DeleteMarkers")
    # Every version goes, so a prefix that is no folder, or a top-level one, is refused.
    warehouse.put_file(key, io.BytesIO(b'{"a":3}\n'))
    for not_a_folder in ("", "json-prepared/project-one", "json-prepared/", "/", "json"):
        with pytest.raises(ValueError, match="not a folder"):
            warehouse.delete_prefix(not_a_folder)
    assert s3.list_object_versions(Bucket="json-files", Prefix=key)["Versions"]
