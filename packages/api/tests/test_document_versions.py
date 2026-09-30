"""The documents bucket keeps old versions (a mistake undone within 30 days), and what a
person deletes loses every version at once: a document deleted, or its project, is not
kept behind as an old version or a delete marker."""

import boto3
import pytest
from moto import mock_aws

from knoria_api.document_store import S3DocumentFiles
from knoria_api.project_deletion import S3Prefixes

BUCKET = "documents"


@pytest.fixture
def s3(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        client = boto3.client("s3")
        client.create_bucket(
            Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "ap-northeast-2"}
        )
        client.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"})
        yield client


def everything(s3, prefix):
    page = s3.list_object_versions(Bucket=BUCKET, Prefix=prefix)
    return [*page.get("Versions", []), *page.get("DeleteMarkers", [])]


def written(s3, prefix):
    # An original written twice, a page image deleted once: versions and a marker.
    s3.put_object(Bucket=BUCKET, Key=f"{prefix}/original.pdf", Body=b"1")
    s3.put_object(Bucket=BUCKET, Key=f"{prefix}/original.pdf", Body=b"2")
    s3.put_object(Bucket=BUCKET, Key=f"{prefix}/pages/1.png", Body=b"p")
    s3.delete_object(Bucket=BUCKET, Key=f"{prefix}/pages/1.png")


def test_a_deleted_document_leaves_no_version_and_no_marker(s3):
    mine, other = "projects/p/documents/d1", "projects/p/documents/d2"
    written(s3, mine)
    written(s3, other)

    S3DocumentFiles(BUCKET).delete_prefix(mine)

    assert everything(s3, mine + "/") == []
    assert len(everything(s3, other + "/")) == 4  # another document is its own


def test_a_deleted_project_leaves_no_document_version_and_no_marker(s3):
    written(s3, "projects/p/documents/d1")
    written(s3, "projects/q/documents/d1")

    S3Prefixes(BUCKET, s3).delete_prefix("projects/p/")

    assert everything(s3, "projects/p/") == []
    assert len(everything(s3, "projects/q/")) == 4
