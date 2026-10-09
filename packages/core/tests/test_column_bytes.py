"""A columnar table's columns' compressed bytes in one partition
(adapters.warehouse.size.column_bytes): each column's share of the chunk bytes in the
footers of its newest partitions' largest files (ranged reads), times its
partition_bytes, summing to them to the byte; the shares checked against the bytes
DuckDB wrote. No data is scanned; a text table, or one whose files cannot be read, is
not measured."""

import struct
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import test_partition_bytes
from test_partition_bytes import BUCKET, DAYS, catalogued, partition

from adapters.warehouse.profile import glue_partitions
from adapters.warehouse.size import column_bytes, partition_bytes
from core.analysis.profile import pin_of
from core.analysis.size import FILES, SAMPLED
from core.sources.athena_glue import storage_format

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
    pin = pin_of(table, partitions)
    whole = partition_bytes(session, table, partitions, pin)
    found, said = column_bytes(session, table, partitions, pin, whole)
    if found:
        assert sum(found.values()) == whole  # the invariant: to the byte
    return (found, said) if why else found


def shared(chunks: dict[str, int], whole: int) -> dict[str, float]:
    total = sum(chunks.values())
    return {c: whole * n / total for c, n in chunks.items()}


def near(found: dict[str, int], want: dict[str, float]) -> bool:
    return found.keys() == want.keys() and all(abs(found[c] - want[c]) < 1 for c in want)


def test_each_column_s_bytes_in_one_partition_are_its_share_of_the_newest_times_the_partition(
    aws, tmp_path
):
    """The SAMPLED newest partitions' chunks, the newest among them (a partition still
    loading has the same columns' mix), give each column its share of partition_bytes."""
    import boto3

    s3 = boto3.client("s3")
    table = catalogued("events", ["part_day"], location=f"s3://{BUCKET}/events/")
    table = table.model_copy(update={"storage_format": "parquet"})
    chunks: list[dict[str, int]] = []
    for i, day in enumerate(DAYS):
        partition(table, (day,), location=f"s3://{BUCKET}/events/part_day={day}")
        data = parquet(tmp_path, 1000 + 10 * i, i)
        s3.put_object(Bucket=BUCKET, Key=f"events/part_day={day}/0.parquet", Body=data)
        s3.put_object(Bucket=BUCKET, Key=f"events/part_day={day}/_SUCCESS", Body=b"")
        chunks.append(sizes(data))
    newest = {c: sum(e[c] for e in chunks[-SAMPLED:]) for c in ("ref", "label")}
    partitions = glue_partitions(aws, table)
    whole = partition_bytes(aws, table, partitions, pin_of(table, partitions))
    assert near(measured(aws, table), shared(newest, whole))


def test_unequal_files_give_shares_by_chunk_bytes_summing_to_the_partition(aws, tmp_path):
    """Files of different sizes and mixes: the FILES largest are read and the shares are of
    their chunk bytes (a count of files never enters), times the partition's bytes."""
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
    whole = FILES * (len(big) + len(small))
    found = measured(aws, table)
    assert sum(found.values()) == whole
    assert near(found, shared(sizes(big), whole))
    # The files not read may mix their columns otherwise (here a small file's label is a
    # tenth of it, a large one's a hundredth): a column's figure is off its own chunks' by
    # no more than the bytes of the files not read.
    unread = FILES * len(small)
    own = {c: FILES * (sizes(big)[c] + sizes(small)[c]) for c in found}
    assert found["label"] < own["label"] and all(abs(found[c] - own[c]) <= unread for c in found)
    # Every file read: the file overhead (footers, page headers) is spread by the shares,
    # each column's figure at or above its own chunks', the conservative way.
    few = catalogued("few", location=f"s3://{BUCKET}/few/").model_copy(
        update={"storage_format": "parquet"}
    )
    for n in range(FILES // 2):
        s3.put_object(Bucket=BUCKET, Key=f"few/big{n}.parquet", Body=big)
        s3.put_object(Bucket=BUCKET, Key=f"few/small{n}.parquet", Body=small)
    found = measured(aws, few)
    own = {c: FILES // 2 * (sizes(big)[c] + sizes(small)[c]) for c in found}
    assert all(found[c] >= own[c] for c in found)


def test_without_partition_bytes_nothing_is_apportioned_said(aws, tmp_path):
    import boto3

    table = catalogued("nobytes", location=f"s3://{BUCKET}/nobytes/").model_copy(
        update={"storage_format": "parquet"}
    )
    boto3.client("s3").put_object(
        Bucket=BUCKET, Key="nobytes/0.parquet", Body=parquet(tmp_path, 50, 0)
    )
    partitions = glue_partitions(aws, table)
    pin = pin_of(table, partitions)
    assert column_bytes(aws, table, partitions, pin, None) == (
        {},
        "column_bytes.no_partition_bytes",
    )


def test_a_table_not_measured_says_why_coded_and_never_with_a_footer_s_bytes(
    aws, tmp_path, caplog, monkeypatch
):
    import boto3

    from core.analysis import size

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


def orc_file(tmp_path: Path, rows: int, names: tuple[str, str]) -> bytes:
    import pyarrow as pa
    import pyarrow.orc as orc

    path = tmp_path / f"f{rows}-{names[0]}.orc"
    table = pa.table({names[0]: list(range(rows)), names[1]: [f"v{i % 7}" for i in range(rows)]})
    orc.write_table(table, path, compression="zlib", stripe_size=64 * 1024)
    return path.read_bytes()


def orc_sizes(data: bytes) -> list[int]:
    """Each field's bytes in file order, read whole (every stripe)."""
    from core.analysis.orc_footer import (
        POSTSCRIPT_MAX,
        footer,
        postscript,
        streams,
    )
    from core.analysis.orc_footer import (
        column_bytes as fields,
    )

    ps = postscript(data[-POSTSCRIPT_MAX:])
    end = len(data) - ps.length - 1
    file = footer(data[end - ps.footer_length : end], ps)
    read = [streams(data[s.footer_at : s.footer_at + s.footer_length], ps) for s in file.stripes]
    return list(fields(file, read).values())


@pytest.mark.parametrize("names", [("ref", "label"), ("_col0", "_col1")])
def test_an_orc_table_s_columns_are_its_fields_streams_by_name_else_by_position(
    aws, tmp_path, names
):
    """An ORC file's fields are the table's columns by name, or by position where the file
    does not name them so (Hive writes _col0, ...): Athena reads ORC by position."""
    import boto3

    from core.sources.catalog import Column

    table = catalogued(f"orc{names[0]}", location=f"s3://{BUCKET}/orc{names[0]}/").model_copy(
        update={
            "storage_format": "orc",
            "columns": [Column(name="Ref", type="bigint"), Column(name="label", type="string")],
        }
    )
    data = orc_file(tmp_path, 20000, names)
    boto3.client("s3").put_object(Bucket=BUCKET, Key=f"orc{names[0]}/0.orc", Body=data)
    found = measured(aws, table)
    assert near(found, shared(dict(zip(("ref", "label"), orc_sizes(data), strict=True)), len(data)))


def test_an_orc_file_of_a_codec_not_read_leaves_the_table_unmeasured_coded(aws, tmp_path):
    import boto3
    import pyarrow as pa
    import pyarrow.orc as orc

    table = catalogued("lz4", location=f"s3://{BUCKET}/lz4/").model_copy(
        update={"storage_format": "orc"}
    )
    path = tmp_path / "lz4.orc"
    orc.write_table(pa.table({"amount": [1.5] * 100}), path, compression="lz4")
    boto3.client("s3").put_object(Bucket=BUCKET, Key="lz4/0.orc", Body=path.read_bytes())
    assert measured(aws, table, why=True) == ({}, "column_bytes.orc_codec_lz4")


@pytest.mark.parametrize("fmt", ["orc", "parquet"])
def test_the_file_layout_is_the_format_and_the_power_of_two_its_median_stripe_is_under(
    aws, tmp_path, fmt
):
    """A floor's samples hold for the layout they were read under (Trino reads an ORC
    stripe under 8 MiB whole): the layout is read from the footers the column bytes read,
    each stripe's or row group's bytes."""
    import boto3

    from core.analysis.size import file_layout
    from core.sources.catalog import Column

    table = catalogued(f"lay{fmt}", location=f"s3://{BUCKET}/lay{fmt}/").model_copy(
        update={
            "storage_format": fmt,
            "columns": [Column(name="ref", type="bigint"), Column(name="label", type="string")],
        }
    )
    data = (
        orc_file(tmp_path, 20000, ("ref", "label")) if fmt == "orc" else parquet(tmp_path, 20000, 0)
    )
    boto3.client("s3").put_object(Bucket=BUCKET, Key=f"lay{fmt}/0.{fmt}", Body=data)
    partitions = glue_partitions(aws, table)
    pin = pin_of(table, partitions)
    groups: list[int] = []
    column_bytes(aws, table, partitions, pin, partition_bytes(aws, table, partitions, pin), groups)
    assert groups and all(0 < g <= len(data) for g in groups)
    median = sorted(groups)[len(groups) // 2]
    assert file_layout(fmt, groups) == f"{fmt}:2^{median.bit_length()}"
    assert file_layout("text", groups) is None and file_layout(fmt, []) is None
