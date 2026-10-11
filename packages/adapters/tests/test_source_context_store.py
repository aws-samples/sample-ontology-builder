from datetime import UTC, datetime

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.document_store import DynamoDocumentRepository
from adapters.persistence.source_context_store import DynamoContextRepository
from adapters.persistence.source_store import DynamoSourceRepository
from application.projects.source_context_store import (
    ContextChanged,
    ContextDraft,
    ContextHead,
    ContextRun,
    InMemoryContextRepository,
)
from core.source_context.model import MaterialInput, UploadOrigin


@pytest.fixture(params=["memory", "dynamo"])
def store(request, monkeypatch):
    if request.param == "memory":
        yield InMemoryContextRepository()
        return
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="contexts",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": key, "AttributeType": "S"} for key in ("PK", "SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield DynamoContextRepository("contexts")


def draft():
    return ContextDraft(
        id="draft",
        project_id="one",
        created_by="editor",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        materials=[MaterialInput(document_id="doc", purpose="schema")],
    )


def test_drafts_and_heads_use_cas_and_are_project_scoped(store):
    first = store.put(draft(), None)
    assert first.version == 1
    updated = store.put(first.model_copy(update={"phase": "review"}), first.version)
    assert updated.version == 2
    with pytest.raises(ContextChanged):
        store.put(first, first.version)
    assert store.get("two", first.id) is None
    assert store.list("two") == []
    head = ContextHead(
        project_id="one", source_id="s", draft_id="draft", configured_revision="r", catalog_key="c"
    )
    head = store.put_head(head, None)
    with pytest.raises(ContextChanged):
        store.put_head(head.model_copy(update={"configured_revision": "other"}), None)
    assert store.head("one", "s").configured_revision == "r"
    if isinstance(store, DynamoContextRepository):
        assert DynamoSourceRepository("contexts").list("one") == []
        assert DynamoDocumentRepository("contexts").list("one") == []


def test_run_pin_material_purpose_and_upload_origin_are_immutable_and_idempotent(store):
    run = ContextRun(project_id="one", run_id="run", source_id="s", revision="r", catalog_key="c")
    store.put_run(run)
    store.put_run(run)
    with pytest.raises(ContextChanged):
        store.put_run(run.model_copy(update={"revision": "different"}))
    store.reserve_material("one", "doc", "schema")
    store.reserve_material("one", "doc", "schema")
    with pytest.raises(ContextChanged):
        store.reserve_material("one", "doc", "guide")
    assert not store.purpose("two", "doc")
    origin = UploadOrigin(relative_path="Service/EU/devices.json", service="Service", region="EU")
    store.put_origin("one", "upload", origin)
    store.put_origin("one", "upload", origin)
    with pytest.raises(ContextChanged):
        store.put_origin("one", "upload", origin.model_copy(update={"region": "US"}))
    assert not store.origin("two", "upload").relative_path


@pytest.mark.parametrize(
    "path", ["../secret.json", "/etc/passwd", "C:\\secret.json", "folder/../../secret", "a\nb"]
)
def test_origin_does_not_admit_absolute_or_escaping_paths(path):
    with pytest.raises(ValueError):
        UploadOrigin(relative_path=path)
