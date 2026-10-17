import gzip
import io
import json
import subprocess
import sys
import tracemalloc
from collections import defaultdict
from dataclasses import replace
from decimal import Decimal

import pytest
from sqlglot import parse_one

from core.sources.json_files import (
    MAX_DIGITS,
    SNIFF_BYTES,
    SOURCE_NAME_CHARS,
    JsonLimits,
    parses_as_json,
    prepare_json,
)
from core.sources.json_sql import ctas, lossy_sql, validate_spec
from core.sources.json_types import JsonFormatError, cell, extended


def prepare(data, name="records.json", **kwargs):
    written = defaultdict(list)
    raw = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
    manifest = prepare_json(
        io.BytesIO(raw),
        name,
        "upload-constant",
        lambda key, row: written[key].append(json.loads(row)),
        **kwargs,
    )
    tables = {
        table.spec.table_name: [
            {
                column.name: row.get(physical)
                for column, physical in zip(table.spec.columns, table.raw_columns, strict=True)
            }
            for row in written[table.key]
        ]
        for table in manifest.tables
    }
    return manifest, tables


@pytest.mark.parametrize(
    "data",
    [
        b'[{"id":"a"},{"id":"b"}]',
        b'{"id":"a"}\n{"id":"b"}\n',
        b'\xef\xbb\xbf [{"id":"a"},{"id":"b"}]',
        gzip.compress(b'[{"id":"a"},{"id":"b"}]'),
    ],
)
def test_content_not_extension_decides_array_jsonl_bom_and_gzip(data):
    manifest, tables = prepare(data, "records.json")
    assert manifest.records == 2
    assert [r["id"] for r in tables["records"]] == ["a", "b"]


def test_independent_and_nested_arrays_keep_parents_without_multiplying_rows():
    manifest, tables = prepare(
        [
            {
                "id": "account",
                "orders": [{"value": 5, "tags": ["x", "y"]}, {"value": 7}],
                "roles": ["reader", "writer", "owner"],
            }
        ]
    )
    assert {name: len(rows) for name, rows in tables.items()} == {
        "records": 1,
        "records_orders": 2,
        "records_orders_tags": 2,
        "records_roles": 3,
    }
    parent = tables["records"][0]
    assert parent["orders_count"] == "2" and parent["roles_count"] == "3"
    assert {r["_parent_id"] for r in tables["records_orders"]} == {parent["_record_id"]}
    first_order = tables["records_orders"][0]
    assert {r["_parent_id"] for r in tables["records_orders_tags"]} == {first_order["_record_id"]}
    assert [r["_index"] for r in tables["records_roles"]] == ["0", "1", "2"]
    assert [r["value"] for r in tables["records_orders"]] == ["5", "7"]
    assert all(t.parent for t in manifest.tables[1:])


def test_all_records_contribute_optional_fields_and_type_widening():
    manifest, tables = prepare([{"n": 2}, {"n": 3.5, "late": True}, {"n": "code"}])
    types = {c.name: c.type for c in manifest.tables[0].spec.columns}
    assert types["n"] == "string" and types["late"] == "boolean"
    assert tables["records"][0]["late"] is None
    assert [r["n"] for r in tables["records"]] == ["2", "3.5", "code"]


def test_null_empty_text_newlines_and_large_ids_survive():
    manifest, tables = prepare(
        [
            {
                "n": None,
                "empty": "",
                "text": 'one\n"two"\n',
                "code": "0004",
                "long_id": 9223372036854775808,
                "amount": {"$numberDecimal": "1.234567890123456789"},
            }
        ]
    )
    row = tables["records"][0]
    assert row["n"] is None and row["empty"] == ""
    assert row["text"] == 'one\n"two"\n' and row["code"] == "0004"
    assert row["long_id"] == "9223372036854775808"
    types = {c.name: c.type for c in manifest.tables[0].spec.columns}
    assert types["long_id"] == types["amount"] == types["code"] == "string"


def test_large_integer_and_decimal_do_not_widen_to_a_lossy_double():
    manifest, _ = prepare([{"n": 9007199254740993}, {"n": 0.5}])
    assert next(c.type for c in manifest.tables[0].spec.columns if c.name == "n") == "string"
    assert cell(Decimal("1.234567890123456789"))[1] == "string"


def test_column_name_collisions_and_reserved_fields_keep_both_values():
    manifest, tables = prepare([{"a": {"b": "nested"}, "a_b": "flat", "_record_id": "customer"}])
    columns = manifest.tables[0].spec.columns
    assert len({c.name for c in columns}) == len(columns)
    row = tables["records"][0]
    assert {"nested", "flat", "customer"} <= set(row.values())
    assert row["_record_id"] != "customer"


def test_retries_have_the_same_keys_schema_and_manifest():
    first = prepare([{"a": [1, None, 3]}, {"a": []}])
    second = prepare([{"a": [1, None, 3]}, {"a": []}])
    assert first == second
    assert first[0].revision() == second[0].revision()
    assert first[1]["records_a"][1]["value"] is None


@pytest.mark.parametrize(
    "data",
    [
        b'{"a":1,"a":2}',
        b'{"a":{"b":1,"b":2}}',
        b'[{"a":1}',
        b"[1,2]",
        b'{"value":NaN}',
        b'{"value":Infinity}',
        b"",
        b"[]",
        b"[{}] garbage",
        b"\x1f\x8bnot-gzip",
        b'[{"a":1e999999999999999999999}]',
    ],
)
def test_malformed_or_non_record_input_is_not_silently_accepted(data):
    with pytest.raises(JsonFormatError):
        prepare(data)


@pytest.mark.parametrize(
    "limits,data",
    [
        (replace(JsonLimits(), bytes=10), [{"x": "long value"}]),
        (replace(JsonLimits(), record_bytes=10), [{"x": "long value"}]),
        (replace(JsonLimits(), output_bytes=10), [{"x": 1}]),
        (replace(JsonLimits(), tables=1), [{"children": [1]}]),
        (replace(JsonLimits(), rows=1), [{"children": [1]}]),
        (replace(JsonLimits(), depth=1), [{"x": {"y": 1}}]),
        (replace(JsonLimits(), columns=1), [{"x": 1}]),
        # The record, its array and two numbers: four values or containers.
        (replace(JsonLimits(), record_values=3), [{"x": [1, 2]}]),
        (replace(JsonLimits(), record_values=3), b'{"y":1}\n{"x":[1,2]}\n'),
        (replace(JsonLimits(), depth=1), [{"x": [[[1]]]}]),
        (replace(JsonLimits(), field_name_bytes=2), [{"abc": 1}]),
    ],
)
def test_limits_are_enforced(limits, data):
    with pytest.raises(JsonFormatError):
        prepare(data, limits=limits)


def test_the_value_count_is_each_record_s_own():
    manifest, _ = prepare(
        [{"x": [1]}, {"x": [2]}, {"x": [3]}], limits=replace(JsonLimits(), record_values=3)
    )
    assert manifest.records == 3


class _Counted(io.RawIOBase):
    def __init__(self, data: bytes):
        self.data, self.read_bytes = io.BytesIO(data), 0

    def readable(self):
        return True

    def readinto(self, buffer):
        chunk = self.data.read(len(buffer))
        buffer[: len(chunk)] = chunk
        self.read_bytes += len(chunk)
        return len(chunk)


@pytest.mark.parametrize(
    "data,message",
    [
        (b'[{"a":[' + b"{}," * 1_000_000 + b"{}]}]", "값 개수"),
        (b'[{"a":' + b"[" * 1_000_000 + b"]" * 1_000_000 + b"}]", "깊이"),
    ],
    ids=["values", "depth"],
)
def test_a_record_too_large_in_memory_is_refused_before_it_is_built(data, message):
    """15 MB of `{},` in one record took 1 GiB of memory built whole (2026-10-10): the
    parser's events are counted, and the file is refused within its first reads."""
    stream = _Counted(data)
    tracemalloc.start()
    try:
        with pytest.raises(JsonFormatError, match=message):
            prepare_json(stream, "x.json", "ns", lambda key, row: None)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    # 200,000 values of `{},` are 600 KB in; the whole record is 3 MB or more.
    assert stream.read_bytes < 1024**2 < len(data)
    # Events with their paths, a string as long as the nesting, took 5 GB for `[` (CI's
    # runner killed the suite, 2026-10-10): what is built stays a small multiple of a read.
    assert peak < 64 * 1024**2


def test_a_deep_sample_is_told_json_without_building_its_paths():
    tracemalloc.start()
    try:
        assert parses_as_json(b"[" * SNIFF_BYTES)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 16 * 1024**2


def test_extended_json_types_and_non_uuid_binary_are_explicit():
    assert extended({"$oid": "0123456789abcdef01234567"}) == "0123456789abcdef01234567"
    assert extended({"$binary": {"base64": "AAAAAAAAAAAAAAAAAAAAAQ==", "subType": "04"}}) == (
        "00000000-0000-0000-0000-000000000001"
    )
    assert extended({"$binary": {"base64": "AQ==", "subType": "00"}}) == {
        "binary_base64": "AQ==",
        "binary_subtype": "00",
    }
    assert extended({"$timestamp": {"t": 1, "i": 2}}) == {
        "timestamp_seconds": 1,
        "timestamp_increment": 2,
    }
    date = extended({"$date": {"$numberLong": "1"}})
    assert cell(date)[:2] == ("1970-01-01 00:00:00.001", "timestamp")
    assert cell(extended({"$date": "2026-01-01T09:00:00.123456+09:00"}))[0] == (
        "2026-01-01T00:00:00.123456+00:00"
    )
    assert cell(extended({"$date": "2026-01-01T09:00:00.123456+09:00"}))[1] == "string"


@pytest.mark.parametrize(
    "value",
    [
        {"$oid": "bad"},
        {"$numberLong": "9223372036854775808"},
        {"$binary": {"base64": "broken!", "subType": "04"}},
        {"$date": "not-a-date"},
        {"$timestamp": {"t": -1, "i": 0}},
    ],
)
def test_bad_declared_types_are_refused_without_echoing_the_value(value):
    with pytest.raises(JsonFormatError, match="Extended JSON"):
        extended(value)


def test_json_sql_uses_physical_fields_and_keeps_chosen_output_names():
    manifest, _ = prepare([{"count": 3, "text": ""}])
    table = manifest.tables[0]
    sql = ctas("data", "raw", table, table.spec, "s3://data/output/")
    assert parse_one(sql, dialect="trino")
    loss = lossy_sql("data", "raw", table, table.spec)
    assert parse_one(loss, dialect="trino")
    assert "IS NOT NULL" in loss
    wrong = table.spec.model_copy(update={"columns": list(reversed(table.spec.columns))})
    with pytest.raises(ValueError):
        validate_spec(table, wrong)


def test_null_empty_objects_and_literal_marker_keys_do_not_collapse():
    _, tables = prepare(
        [
            {"values": [None, {}, [], "", 1, "1"], "a": {}, "a_empty_object": "literal"},
            {"values": [], "a": "{}"},
        ]
    )
    assert [row["_value_kind"] for row in tables["records_values"]] == [
        "null",
        "object",
        "array",
        "string",
        "number",
        "string",
    ]
    assert "true" in tables["records"][0].values()
    assert "literal" in tables["records"][0].values()
    assert "{}" in tables["records"][1].values()


def test_extended_date_nanoseconds_are_not_truncated():
    value = "2026-01-01T00:00:00.123456789Z"
    assert cell(extended({"$date": value}))[:2] == (value, "string")


# In a process of its own: yajl2_c died (exit 139) on Python's int digit limit, and a
# crash would take the test run with it.
LONG_NUMBER = """
import io, sys
from core.sources.json_files import prepare_json
from core.sources.json_types import JsonFormatError
data = sys.stdin.buffer.read()
try:
    prepare_json(io.BytesIO(data), "x.json", "ns", lambda key, row: None)
    print("accepted")
except JsonFormatError as error:
    print("refused", error)
"""


@pytest.mark.parametrize("digits", [4301, MAX_DIGITS])
def test_a_number_too_long_for_python_is_refused_not_a_crash(digits):
    data = b'[{"a":' + b"9" * digits + b"}]"
    done = subprocess.run(
        [sys.executable, "-c", LONG_NUMBER], input=data, capture_output=True, timeout=60
    )
    assert done.returncode == 0, done.stderr.decode()[-2000:]
    assert done.stdout.decode().startswith("refused") and "4,000" in done.stdout.decode()


@pytest.mark.parametrize(
    "data",
    [
        # A run across the 64 KiB reads, and one inside a string.
        b'[{"pad":"' + b"x" * (65536 - 2000) + b'","a":' + b"1" * MAX_DIGITS + b"}]",
        b'[{"a":"' + b"7" * MAX_DIGITS + b'"}]',
        gzip.compress(b'[{"a":' + b"9" * MAX_DIGITS + b"}]"),
    ],
)
def test_a_digit_run_is_counted_across_reads_and_strings(data):
    with pytest.raises(JsonFormatError, match="4,000"):
        prepare(data)


def test_a_digit_run_just_under_the_limit_is_kept():
    _, tables = prepare(b'[{"a":"' + b"7" * (MAX_DIGITS - 1) + b'","b":' + b"1" * 3999 + b"}]")
    row = tables["records"][0]
    assert len(row["a"]) == len(row["b"]) == MAX_DIGITS - 1


def test_a_long_json_path_is_cut_in_the_source_name():
    deep: dict = {"leaf": 1}
    for level in range(8):
        deep = {f"{level}" + "k" * 900: deep}
    manifest, _ = prepare([deep])
    [column] = [c for c in manifest.tables[0].spec.columns if c.name != "_record_id"]
    assert len(column.source_name) == SOURCE_NAME_CHARS
    assert column.source_name.startswith('["7kkk')


@pytest.mark.parametrize(
    "first,expected",
    [
        (b'[{"a":1},{"b":', True),  # cut by the sample's end
        (b'{"a":1}\n{"b":2}\n', True),
        (b"\xef\xbb\xbf [1, 2", True),
        (b'[{"a":"\xea\xb0', True),  # a UTF-8 character cut by the end
        (gzip.compress(b'[{"a":1}]'), True),
        (b"[Date],[Value]\n2026-01-01,3\n", False),
        (b'["a","b"]\n1,2\n', False),
        (b"[1],[2]\n", False),
        (b"{a}", False),
        (b"id,name\n", False),
        ('["국가"]'.encode("cp949"), False),
        (gzip.compress(b"a,b\n"), False),
        (b"\x1f\x8bnot-gzip", False),
    ],
)
def test_json_is_told_from_csv_by_parsing_its_first_bytes(first, expected):
    assert parses_as_json(first) is expected


def test_two_deliveries_of_one_collection_spelled_canonical_relaxed_or_plain_meet_in_one_type():
    """A collection joined from two exports (one canonical Extended JSON, one relaxed or
    plain): each field one column of one type, its wrappers read where they are exactly a
    wrapper (one `$` key), an object that merely has such a key kept as an object."""
    first = [
        {
            "_id": {"$oid": "0123456789ABCDEF01234567"},
            "at": {"$date": {"$numberLong": "1700000000123"}},
            "count": {"$numberInt": "7"},
            "ratio": {"$numberDouble": "0.5"},
            "meta": {"$date": "kept", "by": "a"},
        }
    ]
    second = [
        {
            "_id": "0123456789abcdef01234568",
            "at": {"$date": "2023-11-14T22:13:20.456Z"},
            "count": {"$numberLong": "8"},
            "ratio": 1.25,
            "meta": {"$date": "kept", "by": "b"},
        }
    ]
    joined = b"".join(json.dumps(r).encode() + b"\n" for r in first + second)
    manifest, tables = prepare(joined, "things.jsonl")
    [table] = manifest.tables
    types = {c.name: c.type for c in table.spec.columns}
    assert types == {
        "_record_id": "string",
        "id": "string",
        "at": "timestamp",
        "count": "bigint",
        "ratio": "double",
        "meta_date": "string",
        "meta_by": "string",
    }
    rows = tables["things"]
    assert [r["at"] for r in rows] == ["2023-11-14 22:13:20.123", "2023-11-14 22:13:20.456"]
    assert [r["id"] for r in rows] == ["0123456789abcdef01234567", "0123456789abcdef01234568"]
    assert [r["count"] for r in rows] == ["7", "8"]
    assert [r["meta_date"] for r in rows] == ["kept", "kept"]
