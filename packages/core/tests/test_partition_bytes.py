"""The bytes one partition of a table holds, read from metadata at profile time
(analysis/size.py): what the catalog holds for the newest partitions, else the objects
listed under their locations. No data is scanned; what cannot be read leaves the table
unsized, and the analysis goes on."""

import logging
import sys
from datetime import date, timedelta
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from adapters.warehouse.profile import glue_partitions, profile_table
from adapters.warehouse.size import files_digest, partition_bytes
from core.analysis.profile import RECENT_PARTITIONS, pin_of
from core.sources.catalog import Column, Table

sys.path.insert(0, str(Path(__file__).parent))
from test_profile import TARGET, FakeAthena, budget_of

BUCKET = "lake"
DAYS = [(date(2026, 8, 1) + timedelta(days=i)).isoformat() for i in range(RECENT_PARTITIONS + 6)]


@pytest.fixture
def aws(monkeypatch):
    for name in ("AWS_PROFILE", "AWS_REGION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        boto3.client("glue").create_database(DatabaseInput={"Name": "db"})
        boto3.client("s3").create_bucket(
            Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "ap-northeast-2"}
        )
        yield boto3.Session()


def catalogued(name, keys=(), location="", parameters=None, **storage):
    """A table in Glue, and as the captured catalog declares it."""
    boto3.client("glue").create_table(
        DatabaseName="db",
        TableInput={
            "Name": name,
            "StorageDescriptor": {
                "Columns": [{"Name": "amount", "Type": "double"}],
                "Location": location,
                **storage,
            },
            "PartitionKeys": [{"Name": k, "Type": "string"} for k in keys],
            "Parameters": parameters or {},
        },
    )
    return Table(
        database="db",
        name=name,
        location=location,
        columns=[Column(name="amount", type="double")],
        partition_keys=[Column(name=k, type="string") for k in keys],
    )


def partition(table, values, location="", parameters=None):
    boto3.client("glue").create_partition(
        DatabaseName="db",
        TableName=table.name,
        PartitionInput={
            "Values": list(values),
            "StorageDescriptor": {"Location": location},
            "Parameters": parameters or {},
        },
    )


def stored(key, size):
    boto3.client("s3").put_object(Bucket=BUCKET, Key=key, Body=b"x" * size)


def measured(session, table):
    partitions = glue_partitions(session, table)
    return partition_bytes(session, table, partitions, pin_of(table, partitions))


def test_one_partition_is_a_day_of_the_newest_as_the_catalog_sizes_them(aws):
    table = catalogued("events", ["part_day", "part_group"])
    for i, day in enumerate(DAYS):
        # The older days are far larger: they are not the newest, and not read.
        old = i < len(DAYS) - RECENT_PARTITIONS
        for group, size in (("a", 100), ("b", 300)):
            size = size * 1000 if old else size + i
            partition(table, (day, group), parameters={"totalSize": str(size), "numFiles": "1"})

    # Each day is both its groups; the newest days hold 400 + 2i bytes, the table growing:
    # its bound is the largest of them, the newest's, which no newest day passes (a mean
    # of them is passed by every day after the middle).
    assert measured(aws, table) == 400 + 2 * (len(DAYS) - 1)


def test_a_partition_the_catalog_does_not_size_is_listed_under_its_location(aws):
    table = catalogued("events", ["part_day"], location=f"s3://{BUCKET}/events/")
    for day, size in (("2026-09-01", 1000), ("2026-09-02", 3000)):
        partition(table, (day,), location=f"s3://{BUCKET}/events/part_day={day}")
        stored(f"events/part_day={day}/0.parquet", size // 2)
        stored(f"events/part_day={day}/1.parquet", size // 2)
        # What the engine does not read: a marker file, a job's leftovers.
        stored(f"events/part_day={day}/_SUCCESS", 7)
        stored(f"events/part_day={day}/_temporary/0/2.parquet", 5000)
        stored(f"events/part_day={day}/.1.parquet.crc", 9)
    # A key that only begins like a partition's location is not in it.
    stored("events/part_day=2026-09-020/0.parquet", 100_000)

    assert measured(aws, table) == 3000  # the larger day, listed, its leftovers not counted


def test_a_table_with_no_dated_partition_is_sized_whole(aws):
    held = catalogued("held", location=f"s3://{BUCKET}/held/", parameters={"totalSize": "4096"})
    # A catalog that did not count writes -1 (Athena's CTAS does): listed instead.
    listed = catalogued("listed", location=f"s3://{BUCKET}/listed", parameters={"totalSize": "-1"})
    stored("listed/0.parquet", 500)
    stored("listed/sub/1.parquet", 250)
    grouped = catalogued("grouped", ["part_group"], location=f"s3://{BUCKET}/grouped/")
    for group in ("a", "b"):
        partition(table=grouped, values=(group,), location=f"s3://{BUCKET}/grouped/g={group}/")
        stored(f"grouped/g={group}/0.parquet", 600)

    assert measured(aws, held) == 4096
    assert measured(aws, listed) == 750
    # Every group is read at once: the one partition is all of them.
    assert measured(aws, grouped) == 1200


def test_a_size_that_cannot_be_read_leaves_the_table_unsized(aws, caplog):
    nowhere = catalogued("nowhere", ["part_day"])
    partition(nowhere, ("2026-09-01",))
    missing = catalogued("missing", location="s3://no-such-bucket/missing/")
    unfiled = catalogued("unfiled")
    empty = catalogued("empty", ["part_day"], location=f"s3://{BUCKET}/empty/")

    with caplog.at_level(logging.WARNING):
        sizes = [measured(aws, t) for t in (nowhere, missing, unfiled, empty)]

    assert sizes == [None, None, None, None]
    warned = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warned) == 4
    for table, message in zip((nowhere, missing, unfiled, empty), warned, strict=True):
        assert table.qualified_name in message
    # The table id alone: where its files are is not written to the log.
    assert not any("s3://" in m or "no-such-bucket" in m for m in warned)


def test_the_profile_holds_the_bytes_of_one_partition(aws):
    table = catalogued("events", ["part_day"])
    for day, size in (("2026-09-01", 100), ("2026-09-02", 300)):
        partition(table, (day,), parameters={"totalSize": str(size)})
    meter, _ = budget_of(10**9)

    profile = profile_table(aws, TARGET, table, meter, query=FakeAthena())

    assert profile.partition_bytes == 300  # the larger of the newest
    assert profile.partition.values == {"part_day": "2026-09-02"}


def test_the_files_of_a_table_of_no_partitions_are_known_by_what_they_hold(aws):
    table = catalogued("held", location=f"s3://{BUCKET}/held")
    assert files_digest(aws, table) == ""  # of no files: nothing says it holds no rows
    stored("held/0.parquet", 500)
    stored("held/1.parquet", 250)
    known = files_digest(aws, table)
    assert known and files_digest(aws, table) == known
    # What is beside the table is no part of it.
    stored("held_too/0.parquet", 9)
    assert files_digest(aws, table) == known
    # The same file written again holds what it held; another of its size does not.
    stored("held/1.parquet", 250)
    assert files_digest(aws, table) == known
    boto3.client("s3").put_object(Bucket=BUCKET, Key="held/1.parquet", Body=b"y" * 250)
    rewritten = files_digest(aws, table)
    assert rewritten not in ("", known)
    stored("held/2.parquet", 1)
    more = files_digest(aws, table)
    assert more not in ("", known, rewritten)
    # A table format's log says which of the files are the table's: a row taken out by it alone
    # leaves every file of rows as it was.
    stored("held/_delta_log/00000000000000000001.json", 40)
    assert files_digest(aws, table) not in ("", known, rewritten, more)


def test_where_a_table_s_files_do_not_tell_what_it_holds_nothing_is_said(aws, caplog):
    stored("dated/part_day=2026-09-01/0.parquet", 5)
    dated = catalogued("dated", ["part_day"], location=f"s3://{BUCKET}/dated/")
    assert files_digest(aws, dated) == ""
    assert files_digest(aws, catalogued("view")) == ""  # no location
    # A log and a marker alone are no files of rows.
    stored("bare/_delta_log/0.json", 5)
    assert files_digest(aws, catalogued("bare", location=f"s3://{BUCKET}/bare/")) == ""
    # A list of files kept elsewhere: they may change while the list does not.
    stored("listed/manifest", 5)
    elsewhere = catalogued(
        "listed", location=f"s3://{BUCKET}/listed/",
        InputFormat="org.apache.hadoop.hive.ql.io.SymlinkTextInputFormat",
    )  # fmt: skip
    assert files_digest(aws, elsewhere) == ""
    # More than one listing gives: a digest of the first of them would miss the others.
    for n in range(1001):
        stored(f"many/{n:04}.parquet", 1)
    many = catalogued("many", location=f"s3://{BUCKET}/many/")
    assert files_digest(aws, many) == ""
    boto3.client("s3").delete_object(Bucket=BUCKET, Key="many/0000.parquet")
    assert files_digest(aws, many)
    # Files the role may not list, as a bucket that is not there: said in the log, not raised.
    with caplog.at_level(logging.WARNING):
        assert files_digest(aws, catalogued("gone", location="s3://no-such-bucket/gone/")) == ""
    assert "db.gone" in caplog.text


def test_the_profile_holds_what_a_table_s_files_hold(aws):
    table = catalogued("held", location=f"s3://{BUCKET}/held/")
    stored("held/0.parquet", 500)
    meter, _ = budget_of(10**9)
    profile = profile_table(aws, TARGET, table, meter, query=FakeAthena())
    assert profile.files_digest == files_digest(aws, table) != ""
