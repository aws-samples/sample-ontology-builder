"""A warehouse copied once into our account (sources/warehouse_copy.py): each object read
in parts with the customer's session and written as a multipart upload with ours, its
source ETag kept; done once (a copy of the same size and ETag is skipped); a copy whose
source changed under it leaves nothing; the engine's markers are not copied."""

import sys
from pathlib import Path

import boto3
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import test_partition_bytes
from test_partition_bytes import BUCKET

from knoria_core.sources import warehouse_copy
from knoria_core.sources.warehouse_copy import (
    clients,
    copy_key,
    copy_location,
    copy_object,
    listed,
)

aws = test_partition_bytes.aws  # mocked S3 (the source lake, and our copies bucket)
COPIES = "copies"


@pytest.fixture
def buckets(aws):
    s3 = boto3.client("s3")
    s3.create_bucket(
        Bucket=COPIES, CreateBucketConfiguration={"LocationConstraint": aws.region_name}
    )
    return s3


def _put(s3, key, body):
    s3.put_object(Bucket=BUCKET, Key=key, Body=body)


def test_a_table_s_objects_are_listed_as_the_engine_reads_them_and_copied_under_the_import(
    aws, buckets
):
    _put(buckets, "events/part_day=2026-09-01/0.orc", b"a" * 100)
    _put(buckets, "events/part_day=2026-09-01/_SUCCESS", b"")
    [obj] = listed(buckets, f"s3://{BUCKET}/events/part_day=2026-09-01")
    customer_s3, our_s3 = clients(aws)
    assert copy_object(customer_s3, our_s3, obj, COPIES, "imp1").outcome == "copied"
    key = copy_key("imp1", BUCKET, obj.key)
    got = buckets.get_object(Bucket=COPIES, Key=key)
    assert got["Body"].read() == b"a" * 100 and got["Metadata"]["source-etag"] == obj.etag
    assert copy_location(COPIES, "imp1", f"s3://{BUCKET}/events/") == (
        f"s3://{COPIES}/imp1/{BUCKET}/events/"
    )
    # Run again: the copy holds it already, nothing is read or written.
    assert copy_object(customer_s3, our_s3, obj, COPIES, "imp1").outcome == "done"


def test_a_large_object_is_copied_in_parts_to_the_byte(aws, buckets, monkeypatch):
    monkeypatch.setattr(warehouse_copy, "PART", 5 * 1024 * 1024)
    body = bytes(range(256)) * (11 * 1024 * 1024 // 256 + 3)  # three parts, the last short
    _put(buckets, "big/0.orc", body)
    [obj] = listed(buckets, f"s3://{BUCKET}/big/")
    customer_s3, our_s3 = clients(aws)
    assert copy_object(customer_s3, our_s3, obj, COPIES, "imp1").outcome == "copied"
    copied = buckets.get_object(Bucket=COPIES, Key=copy_key("imp1", BUCKET, obj.key))
    assert copied["Body"].read() == body


def test_a_source_changed_under_the_copy_leaves_nothing_said(aws, buckets):
    _put(buckets, "moving/0.orc", b"old")
    [obj] = listed(buckets, f"s3://{BUCKET}/moving/")
    _put(buckets, "moving/0.orc", b"new and longer")  # its ETag no longer the listed one
    customer_s3, our_s3 = clients(aws)
    done = copy_object(customer_s3, our_s3, obj, COPIES, "imp1")
    assert done.outcome == "failed" and done.reason
    listing = buckets.list_objects_v2(Bucket=COPIES).get("Contents", [])
    assert listing == []
    assert buckets.list_multipart_uploads(Bucket=COPIES).get("Uploads", []) == []


def test_a_source_s_tables_are_made_again_in_our_database_their_locations_the_copy_s(aws):
    """The same columns, SerDe, format and partition keys; every location under the
    import's prefix; every partition registered. Run again, nothing is made twice."""
    from test_partition_bytes import catalogued, partition

    from knoria_core.analysis.profile import glue_partitions
    from knoria_core.sources.warehouse_copy import copy_catalog, glue_clients

    table = catalogued("events", ["part_day"], location=f"s3://{BUCKET}/events/")
    for day in ("2026-09-01", "2026-09-02"):
        partition(table, (day,), location=f"s3://{BUCKET}/events/part_day={day}")
    customer_glue, our_glue = glue_clients(aws)
    tables = [(table.database, table.name, glue_partitions(aws, table))]
    made = copy_catalog(customer_glue, our_glue, tables, COPIES, "imp1", "kcopy_imp1")
    assert (made["tables"], made["partitions"], made["refused"]) == (1, 2, [])
    ours = our_glue.get_table(DatabaseName="kcopy_imp1", Name="events")["Table"]
    theirs = customer_glue.get_table(DatabaseName=table.database, Name="events")["Table"]
    assert ours["StorageDescriptor"]["Location"] == f"s3://{COPIES}/imp1/{BUCKET}/events/"
    assert ours["StorageDescriptor"]["Columns"] == theirs["StorageDescriptor"]["Columns"]
    assert ours["PartitionKeys"] == theirs["PartitionKeys"]
    parts = our_glue.get_partitions(DatabaseName="kcopy_imp1", TableName="events")["Partitions"]
    assert sorted(p["StorageDescriptor"]["Location"] for p in parts) == [
        f"s3://{COPIES}/imp1/{BUCKET}/events/part_day=2026-09-01",
        f"s3://{COPIES}/imp1/{BUCKET}/events/part_day=2026-09-02",
    ]
    again = copy_catalog(customer_glue, our_glue, tables, COPIES, "imp1", "kcopy_imp1")
    assert (again["tables"], again["refused"]) == (0, [])


def test_a_copy_is_deleted_by_its_own_prefix_and_database_alone(aws, buckets):
    """What the copy made goes (its objects, its Glue database); another import's
    objects, and anything not a copy's own, stay."""
    from test_partition_bytes import catalogued

    from knoria_core.sources.warehouse_copy import copy_catalog, delete_copy, glue_clients

    for key in ("imp1/lake/a.orc", "imp1/manifest.jsonl", "imp2/lake/b.orc"):
        buckets.put_object(Bucket=COPIES, Key=key, Body=b"x")
    table = catalogued("whole", location=f"s3://{BUCKET}/whole/")
    customer_glue, our_glue = glue_clients(aws)
    copy_catalog(customer_glue, our_glue, [(table.database, table.name, [])], COPIES, "imp1",
                 "kcopy_imp1")  # fmt: skip
    gone = delete_copy(buckets, our_glue, COPIES, "imp1", "kcopy_imp1")
    assert (gone["objects"], gone["tables"]) == (2, 1)
    left = [o["Key"] for o in buckets.list_objects_v2(Bucket=COPIES)["Contents"]]
    assert left == ["imp2/lake/b.orc"]
    names = [d["Name"] for d in our_glue.get_databases()["DatabaseList"]]
    assert "kcopy_imp1" not in names
    # Deleted already: nothing more to remove, no error.
    assert delete_copy(buckets, our_glue, COPIES, "imp1", "kcopy_imp1")["objects"] == 0
    with pytest.raises(ValueError):
        delete_copy(buckets, our_glue, COPIES, "imp2", "knoria_csv")  # not a copy's database
    with pytest.raises(ValueError):
        delete_copy(buckets, our_glue, COPIES, "", "kcopy_x")  # the whole bucket: never


def test_a_table_s_rows_are_counted_per_partition_or_whole(aws):
    from test_partition_bytes import catalogued

    from knoria_core.sources.warehouse_copy import count_sql

    with_keys = catalogued("events2", ["part_day", "part_group"])
    assert count_sql(with_keys) == (
        'SELECT "part_day", "part_group", count(*) FROM "db"."events2" '
        'GROUP BY "part_day", "part_group" ORDER BY "part_day", "part_group"'
    )
    assert count_sql(catalogued("whole2")) == 'SELECT count(*) FROM "db"."whole2"'
