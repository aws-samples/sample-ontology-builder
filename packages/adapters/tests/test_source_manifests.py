import json
from datetime import UTC, datetime

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.source_store import DynamoSourceRepository
from application.artifacts import ArtifactNotFound, InMemoryArtifactStore
from application.projects.source_serialization import pack, unpack
from application.projects.source_store import CsvTable, FileConfig, Source, SourceChanged
from core.sources.csv_files import CsvColumn, CsvTableSpec
from core.sources.json_files import JsonImport


def source(tables=231, columns=14):
    now = datetime(2026, 10, 18, tzinfo=UTC)
    return Source(
        id="source-one",
        project_id="project-one",
        kind="file_upload",
        name="Files",
        created_at=now,
        updated_at=now,
        status="importing",
        config=FileConfig(
            format_version=1,
            glue_database="knoria_source_one",
            tables=[
                CsvTable(
                    table_name=f"table_{i}",
                    upload_id="upload-one",
                    file_name="large-dataset.jsonl",
                    spec=CsvTableSpec(
                        table_name=f"table_{i}",
                        columns=[
                            CsvColumn(
                                name=f"field_{c:03d}",
                                type="string",
                                source_name="original_path_" * 3,
                            )
                            for c in range(columns)
                        ],
                    ),
                    encoding="utf-8",
                    delimiter="",
                    status="importing",
                    json_input=JsonImport(
                        table_key=f"t_{i:024x}",
                        revision="a" * 64,
                        manifest_key="projects/project-one/uploads/upload-one/preparation/manifest.json",
                        prepared_prefix="json-prepared/project-one/upload-one/version-one/",
                    ),
                )
                for i in range(tables)
            ],
        ),
    )


@pytest.fixture
def stores(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="source-manifests",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield InMemoryArtifactStore()


def repository(objects, enabled=False):
    return DynamoSourceRepository(
        "source-manifests",
        artifacts=objects,
        artifact_bucket="test-artifacts",
        manifest_writes=enabled,
    )


def test_large_source_has_constant_sized_head_and_exact_runtime_round_trip():
    original = source()
    assert len(original.model_dump_json().encode()) > 350_000
    body, objects = pack(original, "test-artifacts")
    assert len(body.encode()) < 2500
    decoded = unpack(body, lambda _bucket, key: objects[key])
    assert decoded.model_dump(mode="json") == original.model_dump(mode="json")
    larger, _ = pack(source(tables=1000), "test-artifacts")
    assert abs(len(larger.encode()) - len(body.encode())) < 10
    specs = json.loads(objects[json.loads(body)["tables"]["specifications"]])
    assert len(specs["uploads"]) == 1


def test_first_rollout_keeps_legacy_writes_but_reads_and_maintains_external_records(stores):
    compatibility, writer = repository(stores), repository(stores, True)
    legacy = source(tables=2)
    compatibility.put_new(legacy)
    raw = compatibility._table.get_item(
        Key={"PK": "PROJECT#project-one", "SK": "SOURCE#source-one"}
    )["Item"]["source"]
    assert "source_storage" not in json.loads(raw)
    expanded = compatibility.get(legacy.project_id, legacy.id)
    expanded.config.tables = source().config.tables
    writer.put(expanded)
    assert writer.storage_size(expanded) < 2500
    prior_reader = compatibility.get(legacy.project_id, legacy.id)
    assert len(prior_reader.config.tables) == 231
    prior_specs = prior_reader._storage_envelope["tables"]["specifications"]
    prior_reader.config.tables[0].status = "ready"
    prior_reader.config.tables[0].imported_at = datetime.now(UTC)
    compatibility.put(prior_reader)
    stored = writer.get(legacy.project_id, legacy.id)
    assert stored.config.tables[0].status == "ready"
    assert stored._storage_envelope["tables"]["specifications"] == prior_specs
    assert len(compatibility.list(legacy.project_id)[0].config.tables) == 231


def test_failed_cas_cannot_publish_another_workers_table_states(stores):
    writer = repository(stores, True)
    original = source(tables=2)
    writer.put_new(original)
    one, stale = (
        writer.get(original.project_id, original.id),
        writer.get(original.project_id, original.id),
    )
    one.config.tables[0].status = "ready"
    writer.put(one)
    stale.config.tables[1].status = "failed"
    with pytest.raises(SourceChanged):
        writer.put(stale)
    current = writer.get(original.project_id, original.id)
    assert [t.status for t in current.config.tables] == ["ready", "importing"]


def test_broken_specification_is_isolated_and_erasure_inventory_never_reads_s3(stores, monkeypatch):
    writer = repository(stores, True)
    broken = source(tables=2)
    writer.put_new(broken)
    healthy = source(tables=1).model_copy(update={"id": "healthy"})
    repository(stores).put_new(healthy)
    raw = writer._table.get_item(Key={"PK": "PROJECT#project-one", "SK": "SOURCE#source-one"})[
        "Item"
    ]["source"]
    stores.delete(json.loads(raw)["tables"]["specifications"])
    reader = repository(stores)
    listed = {s.id: s for s in reader.list("project-one")}
    assert listed["source-one"].storage_unavailable
    assert listed["source-one"].status == "importing"  # do not lose the deletion/import fence
    assert len(listed["healthy"].config.tables) == 1
    with pytest.raises(ValueError, match="cannot overwrite"):
        reader.put(listed["source-one"])
    with pytest.raises(ArtifactNotFound):
        reader.get("project-one", "source-one")
    monkeypatch.setattr(
        stores, "get_json", lambda _key: pytest.fail("erasure inventory must not read S3")
    )
    assert {s.id for s in reader.list_metadata("project-one")} == {"source-one", "healthy"}
    from adapters.persistence.project_deletion import DynamoRecords
    from application.documents.document_store import InMemoryDocumentRepository
    from application.projects.project_deletion import ProjectEraser

    eraser = ProjectEraser(
        reader, InMemoryDocumentRepository(), DynamoRecords("source-manifests"), []
    )
    assert eraser.erase("project-one")[-1] == "records: 2"
    assert reader.list_metadata("project-one") == []


@pytest.mark.parametrize("damage", ["missing", "changed", "foreign", "incomplete"])
def test_manifest_failures_do_not_silently_turn_a_source_into_zero_tables(damage):
    original = source(tables=2)
    body, objects = pack(original, "test-artifacts")
    envelope = json.loads(body)
    key = envelope["tables"]["states"]
    if damage == "missing":
        objects.pop(key)
    elif damage == "changed":
        objects[key] = "{}"
    elif damage == "foreign":
        envelope["tables"]["states"] = key.replace("project-one", "project-other")
        body = json.dumps(envelope)
    else:
        envelope["tables"]["count"] = 99
        body = json.dumps(envelope)
    with pytest.raises((ValueError, KeyError)):
        unpack(body, lambda _bucket, path: objects[path])
