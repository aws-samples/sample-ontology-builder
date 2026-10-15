"""Read fresh Glue through the worker and planner, with only AWS responses replaced."""

import sys
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from adapters.execution import lambdas
from adapters.warehouse import source_access
from application.knowledge.identifier_inventory import IdentifierInventory
from application.projects import source_store
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.sources.catalog import Catalog, Column, Table
from knoria_worker import analysis_worker

sys.path.insert(0, str(Path(__file__).parents[1]))
try:
    import identifier_probe_ops as ops
    import knoria_ops
finally:
    sys.path.pop(0)


class Warehouse:
    def __init__(self):
        self.raw = {
            "Name": "events",
            "TableType": "EXTERNAL_TABLE",
            "PartitionKeys": [],
            "StorageDescriptor": {
                "Location": "s3://bucket/old/",
                "InputFormat": "ParquetInputFormat",
                "SerdeInfo": {"SerializationLibrary": "ParquetHiveSerDe"},
                "Columns": [{"Name": "id", "Type": "string"}],
            },
        }
        self.parts = []
        self.sizes = {"old/": 100, "new/": 6_000_000_000}
        self.calls = []

    def client(self, service):
        return self

    def get_table(self, **kwargs):
        self.calls.append(("get_table", kwargs))
        return {"Table": deepcopy(self.raw)}

    def get_paginator(self, operation):
        def paginate(**kwargs):
            self.calls.append((operation, kwargs))
            if operation == "get_partitions":
                return [{"Partitions": deepcopy(self.parts)}]
            assert operation == "list_objects_v2"
            prefix = kwargs["Prefix"]
            return [{"Contents": [{"Key": f"{prefix}file.parquet", "Size": self.sizes[prefix]}]}]

        return SimpleNamespace(paginate=paginate)

    def head_object(self, **kwargs):
        return {}

    def get_bucket_location(self, **kwargs):
        return {"LocationConstraint": "ap-northeast-2"}


@pytest.fixture
def pipeline(monkeypatch):
    warehouse = Warehouse()
    source = SimpleNamespace(
        id="s",
        project_id="p",
        capture=SimpleNamespace(catalog_key="old"),
        config=source_store.CsvConfig(glue_database="db", tables=[]),
    )
    sources = SimpleNamespace(list=lambda _: [source], get=lambda *_: source)
    captured = Catalog(
        captured_at=datetime.now(UTC),
        databases=["db"],
        tables=[
            Table(
                database="db",
                name="events",
                location="s3://bucket/old/",
                storage_format="parquet",
                columns=[Column(name="id", type="string")],
            ),
        ],
    )
    runner = SimpleNamespace(sources=sources, artifacts=None)
    migrations = SimpleNamespace(
        inventory=IdentifierInventory(None, None, None, None, None, None, sources)
    )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        joins=[],
        concepts=[],
        metrics=[],
        code_domains=[],
        tables=[
            TableKnowledge(
                id="db.events",
                source_id="s",
                database="db",
                name="events",
                columns=[ColumnKnowledge(name="id", type="string")],
            )
        ],
    )
    monkeypatch.setattr(analysis_worker, "_questions", lambda: runner)
    monkeypatch.setattr(
        analysis_worker,
        "get_settings",
        lambda: SimpleNamespace(csv_workgroup="test", csv_query_output="s3://results/"),
    )
    monkeypatch.setattr(source_store, "load_catalog", lambda *_: captured)
    monkeypatch.setattr(source_access, "session_for", lambda _: warehouse)
    monkeypatch.setattr(knoria_ops, "deployed_function", lambda _: "worker")

    def dispatch(worker, event, **kwargs):
        assert event["action"] == "source_probe_inventory"
        return analysis_worker._source_probe_inventory(event)

    monkeypatch.setattr(lambdas, "call", dispatch)
    return warehouse, migrations, snapshot


def test_moved_table_is_sized_at_current_glue_location_and_blocked(pipeline):
    warehouse, migrations, snapshot = pipeline
    reviewed = ops.make_probe_plan(None, migrations, snapshot)
    assert reviewed.ready and reviewed.cases[0].probe.input_bytes == 100
    warehouse.raw["StorageDescriptor"]["Location"] = "s3://bucket/new/"
    fresh = ops.make_probe_plan(None, migrations, snapshot)
    assert not fresh.ready and "6000000000" in fresh.blocked[0]["reason"]
    with pytest.raises(ValueError, match="cannot bound"):
        ops.refreshed_plan(None, migrations, snapshot, reviewed)
    assert warehouse.calls[-1] == ("list_objects_v2", {"Bucket": "bucket", "Prefix": "new/"})


@pytest.mark.parametrize("change", ["location", "serde", "columns", "partition"])
def test_equal_byte_count_does_not_hide_descriptor_changes(pipeline, change):
    warehouse, migrations, snapshot = pipeline
    reviewed = ops.make_probe_plan(None, migrations, snapshot)
    storage = warehouse.raw["StorageDescriptor"]
    if change == "location":
        storage["Location"] = "s3://bucket/new/"
        warehouse.sizes["new/"] = 100
    elif change == "serde":
        storage["SerdeInfo"]["Parameters"] = {"parquet.column.index.access": "true"}
    elif change == "columns":
        storage["Columns"][0]["Type"] = "bigint"
    else:
        warehouse.raw["PartitionKeys"] = [{"Name": "day", "Type": "string"}]
        warehouse.parts = [{"Values": ["2026-10-15"], "StorageDescriptor": deepcopy(storage)}]
    fresh = ops.make_probe_plan(None, migrations, snapshot)
    assert fresh.ready and fresh.cases[0].probe.input_bytes == 100
    with pytest.raises(ValueError, match="changed"):
        ops.refreshed_plan(None, migrations, snapshot, reviewed)
    if change == "partition":
        assert fresh.cases[0].probe.partition == {"day": "2026-10-15"}
        assert any(call[0] == "get_partitions" for call in warehouse.calls)


def test_unsupported_current_format_and_tables_outside_capture_are_refused(pipeline):
    warehouse, migrations, snapshot = pipeline
    refused = analysis_worker._source_probe_inventory(
        {
            "project_id": "p",
            "source_id": "s",
            "tables": ["db.secret"],
        }
    )
    assert "failed" in refused and not warehouse.calls
    warehouse.raw["StorageDescriptor"]["InputFormat"] = "SymlinkTextInputFormat"
    with pytest.raises(ValueError, match="format"):
        ops.make_probe_plan(None, migrations, snapshot)


@pytest.mark.parametrize(
    "config",
    [
        {"catalog": "remote-warehouse"},
        {"table_bucket": "test-tables"},
    ],
)
def test_nondefault_execution_catalog_is_refused_before_default_glue_is_read(pipeline, config):
    from core.sources.athena_glue import AthenaGlueConfig

    warehouse, migrations, snapshot = pipeline
    source = migrations.inventory.sources.list("p")[0]
    source.config = AthenaGlueConfig(
        role_arn="arn:aws:iam::123456789012:role/test",
        region="ap-northeast-2",
        databases=["db"],
        workgroup="test",
        output_location="s3://results/",
        **config,
    )
    with pytest.raises(ValueError, match="default Glue catalog"):
        ops.make_probe_plan(None, migrations, snapshot)
    assert warehouse.calls == []


def test_catalog_change_after_plan_is_rejected_by_the_query_worker(pipeline, monkeypatch):
    from core.sources.athena_glue import AthenaGlueConfig

    _, migrations, snapshot = pipeline
    plan = ops.make_probe_plan(None, migrations, snapshot)
    assert plan.ready
    source = migrations.inventory.sources.list("p")[0]
    source.config = AthenaGlueConfig(
        role_arn="arn:aws:iam::123456789012:role/test",
        region="ap-northeast-2",
        databases=["db"],
        workgroup="test",
        output_location="s3://results/",
        catalog="remote-warehouse",
    )
    monkeypatch.setattr(analysis_worker, "source_query", lambda *_: pytest.fail("Query started"))
    result = analysis_worker._source_query(
        {
            "project_id": "p",
            "source_id": "s",
            "sql": 'SELECT * FROM "db"."events" LIMIT 1',
            "expected_catalog": "AwsDataCatalog",
        }
    )
    assert "catalog changed" in result["failed"]
    assert result["billing_known"] and result["scanned_bytes"] == 0


def test_single_table_over_lambda_limit_preserves_descriptor_checks(pipeline):
    import json

    from adapters.execution.probe_payload import unpack_inventory

    warehouse, migrations, snapshot = pipeline
    warehouse.raw["Parameters"] = {"comment": "description " * 600_000}
    wire = analysis_worker._source_probe_inventory(
        {
            "project_id": "p",
            "source_id": "s",
            "tables": ["db.events"],
        }
    )
    assert wire["wire_format"] == "probe-inventory-gzip-v1"
    assert len(json.dumps(wire)) < 6 * 1024 * 1024
    decoded = unpack_inventory(wire)
    assert (
        decoded["descriptors"]["db.events"]["descriptor"]["table"]["parameters"]
        == warehouse.raw["Parameters"]
    )
    plan = ops.make_probe_plan(None, migrations, snapshot)
    assert plan.ready and plan.cases[0].probe.input_bytes == 100
    warehouse.raw["Parameters"]["comment"] += " changed"
    with pytest.raises(ValueError, match="changed"):
        ops.refreshed_plan(None, migrations, snapshot, plan)
