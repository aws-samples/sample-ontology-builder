"""What a source's tables hold in S3, counted, never read (analysis/inventory.py): objects
and bytes per partition and table, the objects the engine does not read left out, the
encryption kind and its key's account, the region; a part that cannot be listed said."""

import sys
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).parent))
import test_partition_bytes
from test_partition_bytes import BUCKET, catalogued, partition, stored

from knoria_core.analysis.inventory import inventory
from knoria_core.analysis.profile import glue_partitions

aws = test_partition_bytes.aws  # the same Glue and S3, mocked


def test_a_table_s_objects_and_bytes_are_counted_per_partition_its_markers_left_out(aws):
    table = catalogued("events", ["part_day"], location=f"s3://{BUCKET}/events/")
    for day, sizes in (("2026-09-01", [100, 200]), ("2026-09-02", [300])):
        partition(table, (day,), location=f"s3://{BUCKET}/events/part_day={day}")
        for i, size in enumerate(sizes):
            stored(f"events/part_day={day}/{i}.orc", size)
        stored(f"events/part_day={day}/_SUCCESS", 7)  # a job's marker: not read, not counted
    found = inventory(aws, table, glue_partitions(aws, table))
    assert (found.objects, found.bytes) == (3, 600)
    assert {tuple(p.values): (p.objects, p.bytes) for p in found.partitions} == {
        ("2026-09-01",): (2, 300),
        ("2026-09-02",): (1, 300),
    }
    assert found.region == aws.region_name and found.unread == []


def test_its_encryption_is_said_by_kind_and_its_kms_key_by_account_alone(aws):
    s3 = boto3.client("s3")
    table = catalogued("whole", location=f"s3://{BUCKET}/whole/")
    s3.put_object(
        Bucket=BUCKET, Key="whole/0.orc", Body=b"x" * 10, ServerSideEncryption="aws:kms",
        SSEKMSKeyId="arn:aws:kms:us-east-1:123456789012:key/abcd",
    )  # fmt: skip
    found = inventory(aws, table, [])
    assert (found.objects, found.bytes, found.encryption) == (1, 10, "aws:kms")
    assert found.kms_key_account == "123456789012" and found.partitions == []


def test_a_part_that_cannot_be_listed_is_said_and_the_rest_counted(aws):
    table = catalogued("half", ["part_day"], location=f"s3://{BUCKET}/half/")
    partition(table, ("2026-09-01",), location=f"s3://{BUCKET}/half/part_day=2026-09-01")
    partition(table, ("2026-09-02",), location="")  # no location: not listed
    stored("half/part_day=2026-09-01/0.orc", 50)
    found = inventory(aws, table, glue_partitions(aws, table))
    assert (found.objects, found.bytes, found.unread) == (1, 50, ["no location"])
