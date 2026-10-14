"""The documents bucket keeps old versions (a mistake undone within 30 days), and what a
person deletes loses every version at once: a document deleted, or its project, is not
kept behind as an old version or a delete marker."""

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.document_store import S3DocumentFiles
from adapters.persistence.project_deletion import S3Prefixes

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


def test_a_file_is_read_as_the_version_stated_not_the_newest(s3):
    """An original put again after its upload completed is a new version: what stated
    the version it read (the analysis, the link to it) reads that one."""
    files = S3DocumentFiles(BUCKET)
    key = "projects/p/documents/d1/original.pdf"
    files.write(key, b"first", "application/pdf")
    stored = files.stat(key)
    assert stored is not None and stored.size == 5 and stored.version
    files.write(key, b"second, longer", "application/pdf")

    assert files.read(key, stored.version) == b"first"
    assert files.read(key) == b"second, longer"
    assert f"versionId={stored.version}" in files.view_url(key, 60, stored.version)
    assert "versionId" not in files.view_url(key, 60)
    assert files.stat("projects/p/documents/d1/none.pdf") is None


def test_stat_checks_the_pinned_version_even_when_the_latest_key_survives(s3):
    files = S3DocumentFiles(BUCKET)
    key = "projects/p/documents/d1/original.pdf"
    first = s3.put_object(Bucket=BUCKET, Key=key, Body=b"first")["VersionId"]
    s3.put_object(Bucket=BUCKET, Key=key, Body=b"new version")
    assert files.stat(key, first).size == 5
    s3.delete_object(Bucket=BUCKET, Key=key, VersionId=first)
    assert files.stat(key) is not None
    assert files.stat(key, first) is None


def test_a_delete_marker_does_not_hide_a_pinned_original_version(s3):
    files = S3DocumentFiles(BUCKET)
    key = "projects/p/documents/d1/original.pdf"
    version = s3.put_object(Bucket=BUCKET, Key=key, Body=b"original")["VersionId"]
    s3.delete_object(Bucket=BUCKET, Key=key)
    assert files.stat(key) is None
    assert files.stat(key, version).version == version


def test_evidence_availability_follows_the_original_version(s3):
    from datetime import UTC, datetime

    from application.documents.collection_store import InMemoryCollectionRepository
    from application.documents.document_store import (
        InMemoryDocumentRepository,
        analysis_key,
        original_key,
    )
    from application.knowledge.evidence_review import EvidenceReview
    from core.documents.model import Document

    files, documents = S3DocumentFiles(BUCKET), InMemoryDocumentRepository()
    document = Document(
        id="d",
        project_id="p",
        name="memo.md",
        media_type="text/markdown",
        uploaded_by="u",
        uploaded_at=datetime.now(UTC),
        analysis_version=1,
        status="analyzed",
    )
    key = original_key(document)
    first = s3.put_object(Bucket=BUCKET, Key=key, Body=b"original")["VersionId"]
    documents.put(document.model_copy(update={"file_version": first}))
    files.put_json(analysis_key("p", "d", 1), "{}")
    review = EvidenceReview(None, None, None, documents, InMemoryCollectionRepository(), files)
    reference = ["document:d#analysis-1/segment-0"]
    s3.delete_object(Bucket=BUCKET, Key=key)  # Latest is hidden, but the pinned version exists.
    assert review.sources("p", reference)[0].state == "available"
    s3.put_object(Bucket=BUCKET, Key=key, Body=b"replacement")
    s3.delete_object(Bucket=BUCKET, Key=key, VersionId=first)
    assert files.stat(key) is not None
    assert files.stat(analysis_key("p", "d", 1)) is not None
    state = review.sources("p", reference)[0]
    assert (state.state, state.missing_part) == ("missing", "original")
