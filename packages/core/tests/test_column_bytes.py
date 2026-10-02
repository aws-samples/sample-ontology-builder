"""A columnar table's columns' compressed bytes in one partition (analysis/size.column_bytes):
read from the footers of its newest partitions' largest files with ranged reads, scaled to
all of a partition's files, averaged; checked against the bytes DuckDB wrote. No data is
scanned; a text table, or one whose files cannot be read, is not measured."""

import struct
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import test_partition_bytes
from test_partition_bytes import BUCKET, DAYS, catalogued, partition

from knoria_core.analysis.profile import glue_partitions, pin_of
from knoria_core.analysis.size import FILES, SAMPLED, column_bytes
from knoria_core.sources.athena_glue import storage_format

aws = test_partition_bytes.aws  # the same Glue and S3, mocked


def parquet(tmp_path: Path, rows: int, seed: int) -> bytes:
    path = tmp_path / f"f{rows}-{seed}.parquet"
    duckdb.connect().execute(
        f"COPY (SELECT i + {seed} AS Ref, 'v' || ((i + {seed}) % 7) AS label "
        f"FROM range({rows}) t(i)) "
        f"TO '{path}' (FORMAT PARQUET)"
    )
    return path.read_bytes()


def sizes(data: bytes) -> dict[str, int]:
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".parquet") as f:
        f.write(data)
        f.flush()
        said = duckdb.connect().execute(
            "SELECT lower(path_in_schema), sum(total_compressed_size) FROM parquet_metadata(?) "
            "GROUP BY 1",
            [f.name],
        )
        return {str(k): int(v) for k, v in said.fetchall()}


def measured(session, table, why=False):
    partitions = glue_partitions(session, table)
    found, said = column_bytes(session, table, partitions, pin_of(table, partitions))
    return (found, said) if why else found


def test_each_column_s_bytes_in_one_partition_are_its_footers_averaged_over_the_newest(
    aws, tmp_path
):
    import boto3

    s3 = boto3.client("s3")
    table = catalogued("events", ["part_day"], location=f"s3://{BUCKET}/events/")
    table = table.model_copy(update={"storage_format": "parquet"})
    expected: list[dict[str, int]] = []
    for i, day in enumerate(DAYS):
        partition(table, (day,), location=f"s3://{BUCKET}/events/part_day={day}")
        data = parquet(tmp_path, 1000 + 10 * i, i)
        s3.put_object(Bucket=BUCKET, Key=f"events/part_day={day}/0.parquet", Body=data)
        s3.put_object(Bucket=BUCKET, Key=f"events/part_day={day}/_SUCCESS", Body=b"")
        expected.append(sizes(data))
    # The newest partition may be loading still: the SAMPLED before it.
    newest = expected[-SAMPLED - 1 : -1]
    want = {c: round(sum(e[c] for e in newest) / SAMPLED) for c in ("ref", "label")}
    assert measured(aws, table) == want


def test_a_partition_of_more_files_than_are_read_is_scaled_by_bytes_not_by_files(aws, tmp_path):
    """The FILES largest are read, and scaled by all the files' bytes over theirs: a count
    of files would make the largest stand for the small ones too."""
    import boto3

    s3 = boto3.client("s3")
    table = catalogued("many", location=f"s3://{BUCKET}/many/").model_copy(
        update={"storage_format": "parquet"}
    )
    big, small = parquet(tmp_path, 20000, 0), parquet(tmp_path, 200, 1)
    for n in range(FILES):
        s3.put_object(Bucket=BUCKET, Key=f"many/big{n}.parquet", Body=big)
    for n in range(FILES):
        s3.put_object(Bucket=BUCKET, Key=f"many/small{n}.parquet", Body=small)
    one = sizes(big)
    scale = (len(big) + len(small)) / len(big)
    assert measured(aws, table) == {c: round(one[c] * FILES * scale) for c in one}


def test_a_table_not_measured_says_why_coded_and_never_with_a_footer_s_bytes(
    aws, tmp_path, caplog, monkeypatch
):
    import boto3

    from knoria_core.analysis import size

    text = catalogued("text", location=f"s3://{BUCKET}/text/")
    assert measured(aws, text, why=True) == ({}, "column_bytes.not_columnar")
    parquet_table = {"storage_format": "parquet"}
    broken = catalogued("broken", location=f"s3://{BUCKET}/broken/").model_copy(
        update=parquet_table
    )
    secret = b"customer-value-8231"
    body = secret + b"\x19\x0c" + struct.pack("<I", 2) + b"PAR1"  # a footer that ends early
    boto3.client("s3").put_object(Bucket=BUCKET, Key="broken/0.parquet", Body=body)
    found, said = measured(aws, broken, why=True)
    assert (found, said) == ({}, "column_bytes.not_parquet")
    assert secret.decode() not in caplog.text
    # A footer past the cap is not read whole: said, not measured.
    big = catalogued("big", location=f"s3://{BUCKET}/big/").model_copy(update=parquet_table)
    boto3.client("s3").put_object(
        Bucket=BUCKET, Key="big/0.parquet", Body=parquet(tmp_path, 500, 0)
    )
    monkeypatch.setattr(size, "FOOTER_MAX", 10)
    assert measured(aws, big, why=True) == ({}, "column_bytes.footer_over_the_cap")
    empty = catalogued("empty", location=f"s3://{BUCKET}/empty/").model_copy(update=parquet_table)
    assert measured(aws, empty, why=True) == ({}, "column_bytes.no_files")


def test_the_measure_holds_column_paths_and_sizes_alone_none_of_the_statistics(aws, tmp_path):
    """A footer's statistics hold the data's values (a row group's min and max): none of
    them is in what is measured."""
    import boto3

    table = catalogued("stats", location=f"s3://{BUCKET}/stats/").model_copy(
        update={"storage_format": "parquet"}
    )
    path = tmp_path / "stats.parquet"
    duckdb.connect().execute(
        f"COPY (SELECT 'secret-' || i AS label, i AS ref FROM range(100) t(i)) "
        f"TO '{path}' (FORMAT PARQUET)"
    )
    data = path.read_bytes()
    assert b"secret-" in data[-2000:]  # the footer's statistics do carry the values
    boto3.client("s3").put_object(Bucket=BUCKET, Key="stats/0.parquet", Body=data)
    found = measured(aws, table)
    assert set(found) == {"label", "ref"} and all(isinstance(v, int) for v in found.values())
    assert "secret" not in repr(found)


@pytest.mark.parametrize(
    "storage, said",
    [
        (
            {"InputFormat": "org.apache.hadoop.hive.ql.io.parquet.MapredParquetInputFormat"},
            "parquet",
        ),
        ({"InputFormat": "org.apache.hadoop.hive.ql.io.orc.OrcInputFormat"}, "orc"),
        (
            {
                "InputFormat": "org.apache.hadoop.mapred.TextInputFormat",
                "SerdeInfo": {"SerializationLibrary": "org.apache.hadoop.hive.serde2.OpenCSVSerde"},
            },
            "csv",
        ),
        ({"InputFormat": "org.apache.hadoop.mapred.TextInputFormat"}, "text"),
        ({}, ""),
    ],
)
def test_the_storage_format_is_read_from_the_catalog_s_descriptor(storage, said):
    assert storage_format(storage) == said


def test_a_role_refusing_the_read_leaves_the_table_unmeasured_coded_access_denied(aws, tmp_path):
    import boto3
    from botocore.exceptions import ClientError

    table = catalogued("denied", location=f"s3://{BUCKET}/denied/").model_copy(
        update={"storage_format": "parquet"}
    )
    boto3.client("s3").put_object(
        Bucket=BUCKET, Key="denied/0.parquet", Body=parquet(tmp_path, 50, 0)
    )
    real = aws.client

    def client(name, *a, **k):
        made = real(name, *a, **k)
        if name == "s3":

            def refused(**_):
                raise ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "GetObject")

            made.get_object = refused
        return made

    aws.client = client  # type: ignore[method-assign]
    assert measured(aws, table, why=True) == ({}, "column_bytes.AccessDenied")
