"""A columnar table's columns' compressed bytes in one partition (analysis/size.column_bytes):
read from the footers of its newest partitions' largest files with ranged reads, scaled to
all of a partition's files, averaged; checked against the bytes DuckDB wrote. No data is
scanned; a text table, or one whose files cannot be read, is not measured."""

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


def measured(session, table):
    partitions = glue_partitions(session, table)
    return column_bytes(session, table, partitions, pin_of(table, partitions))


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
    newest = expected[-SAMPLED:]
    want = {c: round(sum(e[c] for e in newest) / SAMPLED) for c in ("ref", "label")}
    assert measured(aws, table) == want


def test_a_partition_of_more_files_than_are_read_is_scaled_to_all_of_them(aws, tmp_path):
    import boto3

    s3 = boto3.client("s3")
    table = catalogued("many", location=f"s3://{BUCKET}/many/").model_copy(
        update={"storage_format": "parquet"}
    )
    data = parquet(tmp_path, 2000, 0)
    for n in range(FILES * 2):  # every file alike: twice the files read, twice the bytes
        s3.put_object(Bucket=BUCKET, Key=f"many/{n}.parquet", Body=data)
    one = sizes(data)
    assert measured(aws, table) == {c: one[c] * FILES * 2 for c in one}


def test_a_table_not_written_in_parquet_or_whose_files_cannot_be_read_is_not_measured(aws):
    import boto3

    text = catalogued("text", location=f"s3://{BUCKET}/text/")
    assert measured(aws, text) == {}
    broken = catalogued("broken", location=f"s3://{BUCKET}/broken/").model_copy(
        update={"storage_format": "parquet"}
    )
    boto3.client("s3").put_object(Bucket=BUCKET, Key="broken/0.parquet", Body=b"not parquet!")
    assert measured(aws, broken) == {}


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
