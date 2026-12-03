import re

import boto3
import pytest
import sqlglot
from moto import mock_aws

from adapters.warehouse.profile import pin_partition, profile_table
from core.analysis.athena import AthenaTarget, QueryFailed, QueryResult
from core.analysis.profile import (
    ROWS_KEY,
    PartitionPin,
    ScanMeter,
    partition_filter,
    profile_sql,
    sample_percent,
)
from core.sources.catalog import Column, Table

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


# What only a JSON sample's query (profile.json_sample_sql) says.
JSON_SAMPLE = "count_if(substr(ltrim(v), 1, 1) = '{')"


def columns_in(sql: str) -> list[str]:
    keys = re.search(r"MAP\(ARRAY\[(.*?)\], ARRAY", sql).group(1)
    return [k.strip("'") for k in keys.split(", ")][1:]  # drop the rows key


class FakeAthena:
    """Answers profile queries from fixed column data; any query touching `broken` fails."""

    def __init__(self, scanned=1_000, partition_rows=4, partition=None):
        self.scanned = scanned
        self.partition_rows = partition_rows
        self.queries: list[list[str]] = []
        # Each column's values over the whole partition, for a read of its rare values.
        self.partition = partition or {}
        self.rare_reads: list[str] = []

    def __call__(self, session, target, sql):
        if sql.startswith("SELECT count(*)"):
            return QueryResult(["_col0"], [[str(self.partition_rows)]], 10)
        if JSON_SAMPLE in sql:
            # No column holds JSON objects (test_json_fields reads one that does).
            return QueryResult(["k", "n", "o", "v"], [], 0)
        if "WHERE n <=" in sql:
            self.rare_reads.append(sql)
            asked = re.search(r"MAP\(ARRAY\[(.*?)\], ARRAY", sql).group(1)
            rows = [
                [name, value, str(count)]
                for name in (k.strip("'") for k in asked.split(", "))
                for value, count in self.partition.get(name, [])
            ]
            return QueryResult(["k", "v", "c"], rows, 300)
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
    """A meter, and what is left of `total` once the queries have scanned."""
    left = [total]
    return ScanMeter(consume=lambda n: left.__setitem__(0, left[0] - n)), left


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
    assert profile.cause == ""  # the data's own: published, listed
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


def test_a_table_is_read_whole_whatever_was_scanned_before(session):
    athena = FakeAthena()
    # Nothing left of a budget: every column is still read, and what it scans counted.
    meter, left = budget_of(0)

    profile = profile_table(session, TARGET, SALES, meter, query=athena)

    assert {"guid", "payment_amount", "base_dt"} <= {c.name for c in profile.columns}
    assert profile.unreadable_columns == ["broken"]  # only what fails to read is left out
    assert "budget" not in profile.error
    assert left[0] < 0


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


def test_a_value_most_rows_hold_is_among_the_frequent_whatever_the_hash_sample_keeps():
    """The distinct values listed are a hash-ordered sample (unbiased, for shared-value
    measures): a placeholder most rows hold falls out of it in a column of many values.
    Its most frequent values come back beside it, read from a fifth field (an answer of
    four, from before, reads none). Run on Athena: profile's live check."""
    from core.analysis.profile import FREQUENT_PER_COLUMN, column_profile_of

    sql = profile_sql(SALES, "", ["account_ref"], sample_rows=1000, per_column=3)
    tree = sqlglot.parse_one(sql, dialect="trino")
    assert sum(1 for f in tree.find_all(sqlglot.exp.Filter)) == 2
    assert f"rf <= {FREQUENT_PER_COLUMN}" in sql
    sample = "u7\x021\x01u3\x021\x01u9\x021"
    frequent = "~\x0260\x01u1\x021\x01u2\x021\x01u3\x021\x01u4\x021"
    profile = column_profile_of(
        ["account_ref", "41", "100", sample, frequent], {"account_ref": "string"}, 3
    )
    assert len(profile.values) == 3 and not profile.values_complete
    assert [(v.value, v.count) for v in profile.frequent][:2] == [("~", 60), ("u1", 1)]
    assert (
        column_profile_of(
            ["account_ref", "41", "100", sample], {"account_ref": "string"}, 3
        ).frequent
        == []
    )


@pytest.mark.parametrize("marker", ["-", "~", "#"])
def test_a_placeholder_out_of_the_sample_is_found_among_the_frequent_values(marker):
    """By what it is made of (no letter or digit), whatever symbol it is."""
    from core.analysis.profile import ColumnProfile, ValueCount, no_value_marker

    ids = [ValueCount(value=f"a{i:07}", count=1) for i in range(250)]
    column = ColumnProfile(
        name="account_ref", type="string", non_null=5000, distinct=3053, values_complete=False,
        values=ids, frequent=[ValueCount(value=marker, count=1019), ids[0]],
    )  # fmt: skip
    assert no_value_marker(column.model_copy(update={"frequent": []})) is None
    assert no_value_marker(column) == ValueCount(value=marker, count=1019)


class RefusedAthena(FakeAthena):
    """Every query refused for who asked (a grant missing on our catalog)."""

    def __call__(self, session, target, sql):
        raise QueryFailed(
            "Insufficient permissions to execute the query. User: arn:aws:sts::1:assumed-role/r"
            " is not authorized to perform: glue:GetPartition on resource: t"
        )


def test_a_profile_refused_a_grant_says_its_cause_outside_the_data(session):
    profile = profile_table(session, TARGET, SALES, budget_of(10**9)[0], query=RefusedAthena())
    assert (profile.status, profile.cause) == ("failed", "access.denied")


class BusyOnce(FakeAthena):
    """The first profile query turned away for the engine's load; the halves answer."""

    def __init__(self):
        super().__init__()
        self.turned = False

    def __call__(self, session, target, sql):
        if not sql.startswith("SELECT count(*)") and not self.turned:
            self.turned = True
            raise QueryFailed("TOO_MANY_REQUESTS: rate exceeded")
        return super().__call__(session, target, sql)


def test_a_query_turned_away_then_answered_in_halves_lost_nothing_and_says_no_cause(session):
    profile = profile_table(session, TARGET, SALES, budget_of(10**9)[0], query=BusyOnce())
    # Only `broken` (the data's own) is unreadable: the turned-away read was not lost.
    assert (profile.status, profile.unreadable_columns, profile.cause) == (
        "partial",
        ["broken"],
        "",
    )


def test_what_is_outside_the_data_is_told_from_the_data_s_own():
    from core.analysis.athena import outside_the_data

    class Denied(Exception):
        def __init__(self, message):
            super().__init__(message)
            self.response = {"Error": {"Code": "AccessDeniedException"}}

    assert outside_the_data(Denied("no")) == "access.denied"
    assert outside_the_data(QueryFailed("x is not authorized to perform: glue:GetTable")) == (
        "access.denied"
    )
    assert outside_the_data(QueryFailed("ThrottlingException: Rate exceeded")) == "engine.busy"
    assert outside_the_data(QueryFailed("x", transient=True)) == "engine.busy"
    assert outside_the_data(QueryFailed("HIVE_BAD_DATA: Malformed ORC file")) == ""
    assert outside_the_data(QueryFailed("TYPE_MISMATCH: bigint")) == ""


class ReadThenFailed(FakeAthena):
    """`broken` is read 3 GB into before the engine gives up on it: billed all the same."""

    def __call__(self, session, target, sql):
        if not sql.startswith("SELECT count(*)") and "broken" in columns_in(sql):
            raise QueryFailed("HIVE_BAD_DATA: Error opening file", scanned_bytes=3_000)
        return super().__call__(session, target, sql)


def test_a_profile_query_that_failed_after_reading_is_charged_what_it_scanned(session):
    meter, left = budget_of(10**9)
    profile = profile_table(session, TARGET, SALES, meter, query=ReadThenFailed())
    failed_reads = 3_000 * 3  # the batch holding broken, its half, then broken alone
    assert profile.scanned_bytes == 10 + failed_reads + 1_000 * 2
    assert left[0] == 10**9 - profile.scanned_bytes


def test_a_few_valued_column_knows_the_values_its_sample_missed(session):
    """A flag whose rare value a few rows hold is in no sample of 5,000 of 190,000 rows
    (6 rows of a new-user flag's 1): its values are read
    over the whole pinned partition, once for every such column. A column of many values
    is not read so; the sample's counts stay the sample's."""
    athena = FakeAthena(
        partition_rows=2_000_000,
        partition={"payment_amount": [("100.00", 1_999_990), ("0.00", 10)]},
    )
    meter, left = budget_of(10**9)

    profile = profile_table(session, TARGET, SALES, meter, query=athena)

    [read] = athena.rare_reads
    sqlglot.parse_one(read, dialect="trino")
    assert "TABLESAMPLE" not in read and "LIMIT" not in read
    assert "\"base_dt\" = '2026-09-22'" in read
    # guid (two values, every one listed) and payment_amount are few-valued; the pinned
    # partition key and the column all null in the sample are not.
    asked = re.search(r"MAP\(ARRAY\[(.*?)\], ARRAY", read).group(1)
    assert asked == "'guid', 'payment_amount'"  # no rows key: every row is a value
    amount = next(c for c in profile.columns if c.name == "payment_amount")
    assert [(v.value, v.count) for v in amount.values] == [("100.00", 4)]
    assert [(v.value, v.count) for v in amount.rare] == [("0.00", 10)]
    assert [v.value for v in amount.listed()] == ["100.00", "0.00"]
    assert left[0] == 10**9 - profile.scanned_bytes and profile.scanned_bytes >= 300


def test_a_partition_the_sample_read_whole_is_not_read_again(session):
    athena = FakeAthena(partition_rows=4, partition={"payment_amount": [("0.00", 1)]})
    profile_table(session, TARGET, SALES, budget_of(10**9)[0], query=athena)
    assert athena.rare_reads == []


def test_which_columns_are_read_whole_for_their_rare_values():
    from core.analysis.profile import (
        FEW_VALUES,
        ColumnProfile,
        TableProfile,
        ValueCount,
        few_valued,
    )

    def column(name, distinct, complete=True):
        values = [ValueCount(value=str(i), count=1) for i in range(distinct)]
        return ColumnProfile(
            name=name, type="string", non_null=distinct, distinct=distinct,
            values_complete=complete, values=values,
        )  # fmt: skip

    pin = PartitionPin(values={"base_dt": "2026-09-22"}, partition_count=3, first={}, last={})
    profile = TableProfile(
        database="dw", table="t", status="profiled", partition_rows=190_000,
        sample_rows=5_000, partition=pin,
        columns=[
            column("flag", 1), column("status", FEW_VALUES), column("many", FEW_VALUES + 1),
            column("ids", 250, complete=False), column("empty", 0), column("base_dt", 1),
        ],
    )  # fmt: skip
    assert few_valued(profile) == ["flag", "status"]
    whole = profile.model_copy(update={"partition_rows": 5_000})
    assert few_valued(whole) == []
    # Rows not counted: the sample may have stopped short of the partition.
    assert few_valued(profile.model_copy(update={"partition_rows": None})) == ["flag", "status"]


def test_rare_values_are_those_the_sample_did_not_show_most_first():
    from core.analysis.profile import ColumnProfile, TableProfile, ValueCount, with_rare

    flag = ColumnProfile(
        name="flag", type="string", non_null=5000, distinct=1, values_complete=True,
        values=[ValueCount(value="N", count=5000)],
    )  # fmt: skip
    profile = TableProfile(database="dw", table="t", status="profiled", columns=[flag])
    rows = [["flag", "N", "189000"], ["flag", "X", "3"], ["flag", "Y", "40"], ["other", "1", "2"]]

    [read] = with_rare(profile, rows).columns
    assert [(v.value, v.count) for v in read.rare] == [("Y", 40), ("X", 3)]
    assert read.values == flag.values
    assert with_rare(profile, []).columns == [flag]


def test_rare_values_sql_returns_only_columns_of_few_values_in_the_partition():
    from core.analysis.profile import FEW_VALUES, rare_values_sql

    sql = rare_values_sql(SALES, " WHERE \"base_dt\" = '2026-09-22'", ["guid", "memo"])
    tree = sqlglot.parse_one(sql, dialect="trino")
    assert sql.count('FROM "dw"."sales_txn"') == 1
    assert f"WHERE n <= {FEW_VALUES}" in sql
    assert [c.alias_or_name for c in tree.selects] == ["k", "v", "c"]
