"""The warehouse copy's steps as the operator runs them (knoria_ops warehouse-copy), each
through the worker's own action: the manifest lists what the engine reads, the run copies
it in batches (a run again copies nothing twice), the catalog is made again over the copy,
and the delete leaves nothing of ours while the source is as it was."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import boto3
import pytest

from application.artifacts import InMemoryArtifactStore
from application.projects.source_store import save_catalog
from core.sources.catalog import Catalog

ROOT = Path(__file__).parents[4]
sys.path.insert(0, str(ROOT / "packages/core/tests"))
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import knoria_ops
    import test_partition_bytes
    from test_partition_bytes import BUCKET, catalogued, partition
finally:
    del sys.path[:2]

aws = test_partition_bytes.aws  # mocked S3 and Glue: the source lake, and our account
COPIES = "copies"
IMPORT = "imp1"
DAYS = ("2026-09-01", "2026-09-02")


@pytest.fixture
def worker(aws, monkeypatch):
    from adapters.warehouse import source_access as warehouse_access
    from knoria_worker import analysis_worker, operator_worker

    boto3.client("s3").create_bucket(
        Bucket=COPIES, CreateBucketConfiguration={"LocationConstraint": aws.region_name}
    )
    s3 = boto3.client("s3")
    events = catalogued("events", ["part_day"], location=f"s3://{BUCKET}/events/")
    for day in DAYS:
        partition(events, (day,), location=f"s3://{BUCKET}/events/part_day={day}")
        s3.put_object(Bucket=BUCKET, Key=f"events/part_day={day}/a.orc", Body=b"x" * 300)
        s3.put_object(Bucket=BUCKET, Key=f"events/part_day={day}/_SUCCESS", Body=b"")
    codes = catalogued("codes", location=f"s3://{BUCKET}/codes")
    s3.put_object(Bucket=BUCKET, Key="codes/c.orc", Body=b"y" * 50)
    s3.put_object(Bucket=BUCKET, Key="codes/.c.orc.crc", Body=b"z")

    artifacts = InMemoryArtifactStore()
    save_catalog(
        artifacts,
        "catalog.json",
        Catalog(captured_at="2026-10-06T00:00:00Z", databases=["db"], tables=[events, codes]),
    )
    source = SimpleNamespace(capture=SimpleNamespace(catalog_key="catalog.json"))
    runner = SimpleNamespace(
        artifacts=artifacts,
        sources=SimpleNamespace(get=lambda project, source_id: source),
    )
    monkeypatch.setattr(analysis_worker, "_questions", lambda: runner)
    monkeypatch.setattr(analysis_worker, "project_open", lambda project: True)
    monkeypatch.setattr(
        analysis_worker, "get_settings", lambda: SimpleNamespace(copies_bucket=COPIES)
    )
    # The customer's session: here the same mocked account, read only by the steps.
    monkeypatch.setattr(warehouse_access, "session_for", lambda source, policy=None: aws)
    ids = {"project_id": "p", "source_id": "s", "import_id": IMPORT}
    return lambda action, **event: operator_worker.handler({"action": action, **ids, **event}, None)


def everything(bucket):
    pages = boto3.client("s3").get_paginator("list_objects_v2").paginate(Bucket=bucket)
    return {o["Key"]: o["Size"] for page in pages for o in page.get("Contents", [])}


def test_a_copy_runs_from_its_manifest_to_its_delete(worker, monkeypatch):
    source = everything(BUCKET)
    listed = worker("copy_manifest")
    assert (listed["objects"], listed["bytes"]) == (3, 650)  # no marker, no checksum
    body = boto3.client("s3").get_object(Bucket=COPIES, Key=listed["manifest"])["Body"]
    manifest = [json.loads(line) for line in body.read().decode().splitlines()]
    assert sorted(o["key"] for o in manifest) == [
        "codes/c.orc",
        *(f"events/part_day={day}/a.orc" for day in DAYS),
    ]

    # The operator's run: each batch the worker's copy_objects, as invoke_async calls it.
    monkeypatch.setattr(knoria_ops, "invoke_async", lambda function, payload: worker(**payload))
    args = SimpleNamespace(workers=2, batch_seconds=240.0, batch_objects=1000, log=None)
    ids = {"project_id": "p", "source_id": "s", "import_id": IMPORT}
    assert knoria_ops._copy_run("worker", ids, manifest, args) == 0
    copied = {k: v for k, v in everything(COPIES).items() if not k.endswith("manifest.jsonl")}
    assert copied == {f"{IMPORT}/{BUCKET}/{o['key']}": o["size"] for o in manifest}
    again = worker("copy_objects", objects=[{k: o[k] for k in ("bucket", "key", "size", "etag")}
                                            for o in manifest])  # fmt: skip
    assert {o["outcome"] for o in again["objects"]} == {"done"}

    made = worker("copy_catalog")
    assert (made["database"], made["tables"], made["partitions"], made["refused"]) == (
        f"kcopy_{IMPORT}",
        2,
        2,
        [],
    )
    glue = boto3.client("glue")
    parts = glue.get_partitions(DatabaseName=f"kcopy_{IMPORT}", TableName="events")["Partitions"]
    for p in parts:
        location = p["StorageDescriptor"]["Location"]
        prefix = location.removeprefix(f"s3://{COPIES}/") + "/"
        assert [k for k in copied if k.startswith(prefix)], location  # it reads the copy

    gone = worker("copy_delete")
    assert (gone["objects"], gone["tables"]) == (4, 2)  # the manifest with the copies
    assert everything(COPIES) == {}
    assert f"kcopy_{IMPORT}" not in [d["Name"] for d in glue.get_databases()["DatabaseList"]]
    assert everything(BUCKET) == source
