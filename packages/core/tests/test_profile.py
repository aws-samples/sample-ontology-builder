import re

import boto3
import pytest
import sqlglot
from moto import mock_aws

from knoria_core.analysis.athena import AthenaTarget, QueryFailed, QueryResult
from knoria_core.analysis.profile import (
    ROWS_KEY,
    PartitionPin,
    ScanBudget,
    partition_filter,
    pin_partition,
    profile_sql,
    profile_table,
    sample_percent,
)
from knoria_core.sources.catalog import Column, Table

TARGET = AthenaTarget(workgroup="primary", output_location="s3://out/")

SALES = Table(
    database="dw",
    name="sales_txn",
    columns=[
        Column(name="guid", type="string"),
        Column(name="payment_amount", type="decimal(18,2)"),
        Column(name="broken", type="string"),
        Column(name="tags", type="array<string>"),
        Column(name="memo", type="string"),
    ],
    partition_keys=[Column(name="base_dt", type="string")],
)


def columns_in(sql: str) -> list[str]:
    keys = re.search(r"MAP\(ARRAY\[(.*?)\], ARRAY", sql).group(1)
    return [k.strip("'") for k in keys.split(", ")][1:]  # drop the rows key


class FakeAthena:
    """Answers profile queries from fixed column data; any query touching `broken` fails."""

    def __init__(self, scanned=1_000, partition_rows=4):
        self.scanned = scanned
        self.partition_rows = partition_rows
        self.queries: list[list[str]] = []

    def __call__(self, session, target, sql):
        if sql.startswith("SELECT count(*)"):
            return QueryResult(["_col0"], [[str(self.partition_rows)]], 10)
        names = columns_in(sql)
        self.queries.append(names)
        if "broken" in names:
            raise QueryFailed("HIVE_BAD_DATA: Error opening file")
        data = {
            "guid": [("u1", 3), ("u2", 1)],
            "payment_amount": [("100.00", 4)],
            "base_dt": [("2026-09-22", 4)],
            "memo": [],  # all null in the sample: no row comes back
        }
        rows = [[ROWS_KEY, "1", "4", "1\x024"]]
        for name in names:
            if data.get(name):
                packed = "\x01".join(f"{v}\x02{c}" for v, c in data[name])
                rows.append(
                    [name, str(len(data[name])), str(sum(c for _, c in data[name])), packed]
                )
        return QueryResult(["k", "distinct_count", "non_null", "vals"], rows, self.scanned)


def budget_of(total):
    left = [total]
    return ScanBudget(
        remaining=lambda: left[0], consume=lambda n: left.__setitem__(0, left[0] - n)
    ), left


@pytest.fixture
def session(monkeypatch):
    for name in ("AWS_PROFILE", "AWS_REGION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        glue = boto3.client("glue")
        glue.create_database(DatabaseInput={"Name": "dw"})
        glue.create_table(
            DatabaseName="dw",
            TableInput={
                "Name": "sales_txn",
                "StorageDescriptor": {"Columns": [{"Name": "guid", "Type": "string"}]},
                "PartitionKeys": [{"Name": "base_dt", "Type": "string"}],
            },
        )
        for day in ("2026-09-20", "2026-09-22", "2026-09-21"):
            glue.create_partition(
                DatabaseName="dw",
                TableName="sales_txn",
                PartitionInput={"Values": [day], "StorageDescriptor": {}},
            )
        yield boto3.Session()


def test_sql_is_valid_trino_and_reads_the_table_once():
    sql = profile_sql(
        SALES,
        " WHERE \"base_dt\" = '2026-09-22'",
        ["guid", "payment_amount"],
        sample_rows=5000,
        per_column=250,
    )

    sqlglot.parse_one(sql, dialect="trino")
    assert sql.count('FROM "dw"."sales_txn"') == 1
    assert "LIMIT 5000" in sql


def test_partition_filter_quotes_values_and_keeps_numbers_numeric():
    table = Table(
        database="dw",
        name="t",
        columns=[],
        partition_keys=[Column(name="dt", type="string"), Column(name="hr", type="int")],
    )
    pin = PartitionPin(values={"dt": "o'clock", "hr": "7"}, partition_count=1, first={}, last={})

    assert partition_filter(table, pin) == " WHERE \"dt\" = 'o''clock' AND \"hr\" = 7"
    assert partition_filter(table, None) == ""


def test_newest_partition_is_pinned_from_glue(session):
    pin = pin_partition(session, SALES)

    assert pin.values == {"base_dt": "2026-09-22"}
    assert pin.partition_count == 3
    assert (pin.first, pin.last) == ({"base_dt": "2026-09-20"}, {"base_dt": "2026-09-22"})


def test_unreadable_column_is_isolated_and_the_rest_profiled(session):
    athena = FakeAthena()
    budget, left = budget_of(10_000_000)

    profile = profile_table(session, TARGET, SALES, budget, query=athena)

    assert profile.status == "partial"
    assert profile.unreadable_columns == ["broken"]
    assert "HIVE_BAD_DATA" in profile.error
    assert {c.name for c in profile.columns} == {"guid", "payment_amount", "memo", "base_dt"}
    guid = next(c for c in profile.columns if c.name == "guid")
    assert (guid.non_null, guid.distinct, guid.values_complete) == (4, 2, True)
    assert [(v.value, v.count) for v in guid.values] == [("u1", 3), ("u2", 1)]
    memo = next(c for c in profile.columns if c.name == "memo")
    assert (memo.non_null, memo.values) == (0, [])
    assert profile.sample_rows == 4
    assert all("tags" not in q for q in athena.queries)  # complex types are not cast
    assert left[0] == 10_000_000 - profile.scanned_bytes
    assert "\"base_dt\" = '2026-09-22'" in profile_sql(
        SALES, partition_filter(SALES, profile.partition), ["guid"], sample_rows=1, per_column=1
    )


def test_an_exhausted_budget_stops_before_querying(session):
    athena = FakeAthena()
    budget, _ = budget_of(0)

    profile = profile_table(session, TARGET, SALES, budget, query=athena)

    assert profile.status == "skipped_budget"
    assert athena.queries == []


def test_budget_running_out_mid_table_is_partial(session):
    athena = FakeAthena(scanned=600)
    # The full-width query fails (unbilled); the first half then spends the whole budget.
    budget, _ = budget_of(500)

    profile = profile_table(session, TARGET, SALES, budget, query=athena)

    assert profile.status == "partial"
    assert profile.error == "scan budget exhausted"
    assert profile.columns  # what was read before the budget ran out is kept


def test_large_partitions_are_sampled_across_all_rows(session):
    athena = FakeAthena(partition_rows=2_000_000)
    sql_seen = []

    def spy(session, target, sql):
        sql_seen.append(sql)
        return athena(session, target, sql)

    budget, _ = budget_of(10**9)
    profile = profile_table(session, TARGET, SALES, budget, query=spy)

    assert profile.partition_rows == 2_000_000
    assert profile.sample_percent == pytest.approx(0.3)
    assert "TABLESAMPLE BERNOULLI (0.3)" in sql_seen[1]
    sqlglot.parse_one(sql_seen[1], dialect="trino")


def test_small_partitions_are_read_whole():
    assert sample_percent(4_000, 5_000) == 100.0
    assert sample_percent(None, 5_000) == 100.0


def test_only_temporal_partition_keys_are_pinned(session):
    glue = boto3.client("glue")
    glue.create_table(
        DatabaseName="dw",
        TableInput={
            "Name": "codes",
            "StorageDescriptor": {"Columns": [{"Name": "code", "Type": "string"}]},
            "PartitionKeys": [{"Name": "group_id", "Type": "string"}],
        },
    )
    for group in ("G10001", "G60006"):
        glue.create_partition(
            DatabaseName="dw",
            TableName="codes",
            PartitionInput={"Values": [group], "StorageDescriptor": {}},
        )
    codes = Table(
        database="dw",
        name="codes",
        columns=[Column(name="code", type="string")],
        partition_keys=[Column(name="group_id", type="string")],
    )

    pin = pin_partition(session, codes)

    # A code group is not "the newest"; every group is needed.
    assert pin.values == {} and pin.temporal_keys == []
    assert partition_filter(codes, pin) == ""
    assert pin_partition(session, SALES).temporal_keys == ["base_dt"]
