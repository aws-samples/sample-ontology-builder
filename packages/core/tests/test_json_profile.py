"""A profile of a table knows the fields of a text column holding JSON objects: read from
a sample of its values whole (profile.json_sample_sql), after its own profile, and left as
text when that read fails (test_json_fields reads the fields themselves). Each field is
then profiled as a column is (json_values): over the sample, and over the pinned
partition when it holds few values; a read that fails leaves its fields unprofiled."""

import json
import re

import sqlglot
from test_profile import JSON_SAMPLE, SALES, TARGET, FakeAthena, budget_of, session  # noqa: F401

from adapters.warehouse.profile import profile_json_fields, profile_table
from core.analysis.athena import QueryFailed, QueryResult
from core.analysis.json_text import AS_JSON, JsonField, json_fields
from core.analysis.profile import FEW_VALUES, ROWS_KEY, VALUES_PER_COLUMN

VALUES = [
    json.dumps({"autopay": "Yes", "plan": {"tier": "High", "fee": 12.5}, "tags": ["a"]}),
    json.dumps({"autopay": "No", "plan": {"tier": "Low", "fee": 3}, "tags": []}),
]
# What each field holds over the sample (as json_extract_scalar reads it), and over the
# whole partition (a value the sample missed). `plan.fee` held no value in the sample.
SAMPLED = {
    "autopay": [("Yes", 3), ("No", 1)],
    "plan.tier": [(f"t{i}", 1) for i in range(30)],
}
PARTITION = {"autopay": [("Yes", 900), ("No", 99), ("Maybe", 1)]}
FIELD_READ = "JSON_EXTRACT_SCALAR("


def _keys(sql):
    keys = re.search(r"MAP\(ARRAY\[(.*?)\], ARRAY", sql).group(1)
    return [k.strip("'") for k in keys.split(", ")]


def _named(key):
    """The name of the field a profile key (json_values.field_key) is of."""
    return JsonField.model_validate({"path": json.loads(key)[1:], "kind": "text", "seen": 1}).name


class JsonAthena(FakeAthena):
    """FakeAthena whose `memo` holds JSON objects past the profile's value length."""

    def __init__(
        self, fail=False, fail_fields=False, partition_rows=4, values=VALUES, sampled=None
    ):
        super().__init__(partition_rows=partition_rows)
        self.values, self.sampled = values, SAMPLED if sampled is None else sampled
        self.fail = fail
        self.fail_fields = fail_fields
        self.json_reads: list[str] = []
        self.field_reads: list[str] = []
        self.field_rare_reads: list[str] = []

    def __call__(self, session, target, sql):  # noqa: F811
        if JSON_SAMPLE in sql:
            self.json_reads.append(sql)
            if self.fail:
                raise QueryFailed("HIVE_BAD_DATA", scanned_bytes=7)
            # `guid`'s values were listed for every sampled row, none an object: not asked.
            assert _keys(sql) == ["memo"]
            rows = [["memo", "4", "4", v] for v in self.values]
            return QueryResult(["k", "n", "o", "v"], rows, 50)
        if FIELD_READ in sql and "WHERE n <=" in sql:
            self.field_rare_reads.append(sql)
            rows = [
                [key, value, str(count)]
                for key in _keys(sql)
                for value, count in PARTITION.get(_named(key), [])
            ]
            return QueryResult(["k", "v", "c"], rows, 30)
        if FIELD_READ in sql:
            self.field_reads.append(sql)
            if self.fail_fields:
                raise QueryFailed("HIVE_BAD_DATA", scanned_bytes=5)
            rows = [[ROWS_KEY, "1", "4", "1\x024"]]
            for key in _keys(sql)[1:]:
                data = self.sampled.get(_named(key))
                if data:
                    packed = "\x01".join(f"{v}\x02{c}" for v, c in data)
                    rows.append([key, str(len(data)), str(sum(c for _, c in data)), packed])
            return QueryResult(["k", "distinct_count", "non_null", "vals"], rows, 20)
        return super().__call__(session, target, sql)


def plain_scan(session, partition_rows=4):  # noqa: F811
    athena = FakeAthena(partition_rows=partition_rows)
    return profile_table(session, TARGET, SALES, budget_of(10**9)[0], query=athena)


def test_a_profile_knows_the_fields_of_a_json_column(session):  # noqa: F811
    athena = JsonAthena()
    meter, left = budget_of(10**9)
    profile = profile_table(session, TARGET, SALES, meter, query=athena)
    by_name = {c.name: c for c in profile.columns}
    assert by_name["memo"].json_sample.model_dump() == {
        "nonempty_text_rows": 4,
        "rows_starting_with_object_brace": 4,
        "full_values_examined": 2,
    }
    assert len(athena.json_reads) == 1
    assert [f.name for f in by_name["memo"].json_fields][:3] == ["autopay", "plan.tier", "plan.fee"]
    assert by_name["guid"].json_fields == []
    without = plain_scan(session)
    # The sample read every row of the partition (4): no field is read again whole.
    assert len(athena.field_reads) == 1 and not athena.field_rare_reads
    assert profile.scanned_bytes == without.scanned_bytes + 50 + 20
    assert left[0] == 10**9 - profile.scanned_bytes


def test_each_field_of_a_value_is_profiled_as_a_column_is(session):  # noqa: F811
    athena = JsonAthena()
    profile = profile_table(session, TARGET, SALES, budget_of(10**9)[0], query=athena)
    [sql] = athena.field_reads
    # One read of the JSON column, over the sample the columns were read from.
    tree = sqlglot.parse_one(sql, dialect="trino")
    assert sql.count('FROM "dw"."sales_txn"') == 1 and "LIMIT 5000" in sql
    assert 'SELECT "memo" FROM' in sql
    assert {t.name for t in tree.find_all(sqlglot.exp.Table)} >= {"sales_txn"}
    assert f"FILTER (WHERE rn <= {VALUES_PER_COLUMN})" in sql
    # Each field of a value is read by its text, keyed by its column and path; no list.
    assert _keys(sql)[1:] == [
        '["memo","autopay"]',
        '["memo","plan","tier"]',
        '["memo","plan","fee"]',
    ]
    assert "JSON_EXTRACT_SCALAR(\"memo\", '$.plan.tier')" in sql and "TRY_CAST" not in sql
    fields = {tuple(f.path): f for f in profile.json_field_profiles}
    assert list(fields) == [("autopay",), ("plan", "tier"), ("plan", "fee")]
    autopay, tier, fee = fields.values()
    assert (autopay.name, autopay.type, autopay.non_null, autopay.distinct) == (
        "memo",
        "varchar",
        4,
        2,
    )
    assert [(v.value, v.count) for v in autopay.values] == [("Yes", 3), ("No", 1)]
    assert autopay.values_complete and tier.distinct == 30 and tier.values_complete
    # No value in the sample: it holds none there.
    assert (fee.non_null, fee.distinct, fee.values, fee.values_complete) == (0, 0, [], True)


def test_a_field_of_few_values_is_read_over_the_partition_for_those_the_sample_missed(
    session,  # noqa: F811
):
    athena = JsonAthena(partition_rows=1000)
    profile = profile_table(session, TARGET, SALES, budget_of(10**9)[0], query=athena)
    [rare] = athena.field_rare_reads
    # The fields of few values (autopay's 2, plan.tier's 30), over the whole partition.
    assert FEW_VALUES >= 30
    assert _keys(rare) == ['["memo","autopay"]', '["memo","plan","tier"]']
    assert "TABLESAMPLE" not in rare and 'SELECT "memo" FROM' in rare
    sqlglot.parse_one(rare, dialect="trino")
    autopay = next(f for f in profile.json_field_profiles if f.path == ["autopay"])
    assert [(v.value, v.count) for v in autopay.rare] == [("Maybe", 1)]


def test_a_failed_json_sample_leaves_the_columns_text_and_counts_its_scan(session):  # noqa: F811
    athena = JsonAthena(fail=True)
    profile = profile_table(session, TARGET, SALES, budget_of(10**9)[0], query=athena)
    assert athena.json_reads and all(not c.json_fields for c in profile.columns)
    assert not athena.field_reads and profile.json_field_profiles == []
    without = plain_scan(session)
    assert profile.status == without.status  # `broken`'s (FakeAthena's), not the JSON read
    assert profile.scanned_bytes == without.scanned_bytes + 7


def test_a_failed_field_read_leaves_the_fields_unprofiled_and_counts_its_scan(session):  # noqa: F811
    athena = JsonAthena(fail_fields=True, partition_rows=1000)
    profile = profile_table(session, TARGET, SALES, budget_of(10**9)[0], query=athena)
    memo = next(c for c in profile.columns if c.name == "memo")
    assert memo.json_fields and profile.json_field_profiles == []
    assert not athena.field_rare_reads
    without = plain_scan(session, partition_rows=1000)
    assert profile.status == without.status
    assert profile.scanned_bytes == without.scanned_bytes + 50 + 5


# Each row's `memo`: a tuple of two readings, and a JSON object written as text.
TUPLES = [
    json.dumps({"autopay": "Yes", "point": [1.5, "n"], "via": json.dumps({"app": "web"})}),
    json.dumps({"autopay": "No", "point": [2, "s"], "via": json.dumps({"app": "ios"})}),
]
TUPLES_SAMPLED = {"point[0]": [("1.5", 1), ("2", 1)], "via->app": [("web", 3), ("ios", 1)]}


def test_a_profile_knows_a_tuples_positions_and_a_json_texts_fields_and_profiles_them(
    session,  # noqa: F811
):
    athena = JsonAthena(values=TUPLES, sampled=TUPLES_SAMPLED)
    profile = profile_table(session, TARGET, SALES, budget_of(10**9)[0], query=athena)
    memo = next(c for c in profile.columns if c.name == "memo")
    assert [f.name for f in memo.json_fields] == [
        "autopay",
        "point",
        "via",
        "point[0]",
        "point[1]",
        "via->app",
    ]
    assert memo.json_beyond_keys_read
    # Each profiled by its own key and read: a position, a text read as JSON.
    [sql] = athena.field_reads
    keys = _keys(sql)
    assert '["memo","point",0]' in keys and '["memo","via",{"parse":"json"},"app"]' in keys
    assert "'$.point[0]'" in sql and "JSON_EXTRACT_SCALAR(JSON_EXTRACT_SCALAR(" in sql
    sqlglot.parse_one(sql, dialect="trino")
    fields = {tuple(f.path): f for f in profile.json_field_profiles}
    assert [(v.value, v.count) for v in fields[("via", AS_JSON, "app")].values] == [
        ("web", 3),
        ("ios", 1),
    ]
    assert fields[("point", 0)].distinct == 2 and fields[("point", 1)].non_null == 0


def test_knowledge_from_before_has_its_objects_read_again_for_fields_beyond_keys(
    session,  # noqa: F811
):
    known = [f for f in json_fields(2, 2, TUPLES) if f.path == f.keys]
    athena = JsonAthena(values=TUPLES, sampled=TUPLES_SAMPLED)
    profile = profile_json_fields(
        SALES,
        None,
        [("memo", known)],
        lambda sql: athena(session, TARGET, sql),
        budget_of(10**9)[0],
        sought=["memo"],
    )
    [memo] = profile.columns
    assert memo.json_beyond_keys_read
    assert [f.name for f in memo.json_fields][3:] == ["point[0]", "point[1]", "via->app"]
    # The fields beyond keys profiled with those asked.
    read = [tuple(f.path) for f in profile.json_field_profiles]
    assert ("autopay",) in read and ("point", 0) in read and ("via", AS_JSON, "app") in read
    # A read of the objects that fails leaves the column as it was: not read again.
    failing = JsonAthena(fail=True, values=TUPLES, sampled=TUPLES_SAMPLED)
    profile = profile_json_fields(
        SALES,
        None,
        [("memo", known)],
        lambda sql: failing(session, TARGET, sql),
        budget_of(10**9)[0],
        sought=["memo"],
    )
    assert profile.columns == [] and profile.scanned_bytes >= 7
    asked = {tuple(f.path) for f in known if f.kind != "array"}
    assert {tuple(f.path) for f in profile.json_field_profiles} == asked
