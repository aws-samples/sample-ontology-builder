"""A text column holding JSON objects is known by its fields, and read by them.

Synthetic accounts: each row's `attrs` text is a JSON object of its billing details (a
flag, a nested tier, a number). The analysis finds the fields from a sample of the
column's values; the catalog the SQL writer reads lists each with the SQL that reads it;
that SQL filters, groups and aggregates by the field (on DuckDB, as Trino runs it); the
firewall lets it read a column the person may see, and none of a column they may not.
"""

import json
import re
from datetime import date

import pytest
import sqlglot
from test_profile import JSON_SAMPLE, SALES, TARGET, FakeAthena, budget_of, session  # noqa: F401
from test_query_semantics import TODAY, _ran, column, loaded, snapshot, table

from adapters.warehouse.profile import profile_table
from core.analysis.athena import QueryFailed, QueryResult
from core.analysis.json_text import (
    JsonField,
    field_sql,
    fields_shown,
    json_candidates,
    json_fields,
    json_path,
    sampled,
)
from core.analysis.profile import ColumnProfile, ValueCount, json_sample_sql
from core.knowledge.json_columns import with_field_columns
from core.query import direct, intent
from core.query.firewall import DataScope, Refused, guard_sql, source_columns, visible
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.spec import Condition, Dimension, Gap, Measure, QuerySpec
from core.sources.catalog import Column, Table

ROWS = [
    {"autopay": "Yes", "plan": {"tier": "High", "fee": 12.5}, "paperless": True},
    {"autopay": "No", "plan": {"tier": "Low", "fee": 3}, "paperless": False},
    {"autopay": "Yes", "plan": {"tier": "High", "fee": 20}, "tags": ["a"]},
    {"autopay": "Yes", "plan": {"tier": "Low", "fee": 1.5}, "paperless": True},
]
VALUES = [json.dumps(r) for r in ROWS]


def fields_of(values=VALUES, non_null=None, opening=None):
    return json_fields(non_null or len(values), opening or len(values), values)


def test_the_fields_of_json_objects_are_their_paths_kinds_and_values():
    found = {f.name: f for f in fields_of()}
    assert list(found) == ["autopay", "plan.tier", "plan.fee", "paperless", "tags"]
    assert found["autopay"].kind == "text" and found["autopay"].values == ["Yes", "No"]
    assert found["plan.tier"].path == ["plan", "tier"] and found["plan.tier"].seen == 4
    assert found["plan.fee"].kind == "number" and found["plan.fee"].values[:2] == ["12.5", "3"]
    # A boolean is read as json_extract_scalar returns it.
    assert found["paperless"].kind == "boolean" and found["paperless"].values == ["true", "false"]
    assert found["paperless"].seen == 3
    assert found["tags"].kind == "array" and found["tags"].values == []


def test_a_column_mostly_not_json_objects_has_no_fields():
    # Half its values are no object: free text that sometimes holds one.
    assert fields_of([*VALUES[:2], "plain note", "[1, 2]"]) == []
    # Most of its values did not open an object at all (the sample read only those that do).
    assert fields_of(VALUES, non_null=10, opening=4) == []
    # One object is no convention of the column.
    assert fields_of(VALUES[:1]) == []
    assert json_fields(0, 0, []) == []


def test_a_field_number_in_some_rows_and_text_in_others_is_text_and_a_mixed_list_is_dropped():
    values = [json.dumps({"code": 1, "x": [1]}), json.dumps({"code": "A1", "x": 2})]
    found = {f.name: f for f in fields_of(values)}
    assert found["code"].kind == "text" and found["code"].values == ["1", "A1"]
    assert "x" not in found


def test_paths_stop_at_their_depth_and_fields_at_their_count():
    deep = {"a": {"b": {"c": {"d": {"e": 1}}, "c2": 2}}}
    found = [f.name for f in fields_of([json.dumps(deep)] * 2)]
    assert found == ["a.b.c2"]  # a.b.c.d is past the depth: its object is not read
    wide = [json.dumps({f"k{i}": i for i in range(200)})] * 2
    assert len(fields_of(wide)) == 80


def test_a_key_not_a_plain_name_is_bracketed_in_its_path():
    assert json_path(["plan", "tier"]) == "$.plan.tier"
    assert json_path(["auto pay", 'say "hi"']) == '$["auto pay"]["say \\"hi\\""]'


def test_each_field_is_read_by_its_kind():
    text, number, flag, listed = (
        JsonField(path=["plan", "tier"], kind="text", seen=1),
        JsonField(path=["plan", "fee"], kind="number", seen=1),
        JsonField(path=["paperless"], kind="boolean", seen=1),
        JsonField(path=["tags"], kind="array", seen=1),
    )
    assert field_sql("attrs", text, "t") == "JSON_EXTRACT_SCALAR(t.\"attrs\", '$.plan.tier')"
    assert field_sql("attrs", number) == (
        "TRY_CAST(JSON_EXTRACT_SCALAR(\"attrs\", '$.plan.fee') AS DOUBLE)"
    )
    assert field_sql("attrs", flag) == "JSON_EXTRACT_SCALAR(\"attrs\", '$.paperless')"
    assert field_sql("attrs", listed) == "JSON_EXTRACT(\"attrs\", '$.tags')"


# --- the analysis: which columns are sampled, and the sample read --------------------

ACCOUNTS = Table(
    database="dw",
    name="accounts",
    columns=[
        Column(name="id", type="string"),
        Column(name="attrs", type="string"),
        Column(name="note", type="varchar(200)"),
        Column(name="balance", type="double"),
    ],
)


def profiled(name, values, non_null):
    return ColumnProfile(
        name=name,
        type="string",
        non_null=non_null,
        distinct=len(values),
        values_complete=False,
        values=[ValueCount(value=v, count=1) for v in values],
    )


def test_text_columns_whose_profile_leaves_json_possible_are_sampled():
    profiles = {
        # Every row's value listed, none an object: not sampled.
        "id": profiled("id", ["a1", "a2"], 1000),
        # Its values were past the profile's length: none listed.
        "attrs": profiled("attrs", [], 0),
        # A short object listed.
        "note": profiled("note", ['{"a": 1}', "x"], 900),
        "balance": profiled("balance", ["1.0"], 0),  # not text
    }
    assert json_candidates(ACCOUNTS, profiles, 1000) == ["attrs", "note"]


def test_the_sample_sql_is_valid_trino_and_returns_objects_of_json_columns_only():
    sql = json_sample_sql(ACCOUNTS, "", ["attrs", "note"], 12.5)
    tree = sqlglot.parse_one(sql, read="trino")
    assert "TABLESAMPLE BERNOULLI (12.5)" in sql
    assert {t.name for t in tree.find_all(sqlglot.exp.Table)} >= {"accounts"}
    assert sampled([["attrs", "4", "4", VALUES[0]], ["attrs", "4", "4", VALUES[1]]]) == {
        "attrs": (4, 4, VALUES[:2])
    }


class JsonAthena(FakeAthena):
    """FakeAthena whose `memo` holds JSON objects past the profile's value length."""

    def __init__(self, fail=False):
        super().__init__()
        self.fail = fail
        self.json_reads: list[str] = []

    def __call__(self, session, target, sql):  # noqa: F811
        if JSON_SAMPLE in sql:
            self.json_reads.append(sql)
            if self.fail:
                raise QueryFailed("HIVE_BAD_DATA", scanned_bytes=7)
            asked = re.search(r"MAP\(ARRAY\[(.*?)\], ARRAY", sql).group(1)
            # `guid`'s values were listed for every sampled row, none an object: not asked.
            assert [k.strip("'") for k in asked.split(", ")] == ["memo"]
            rows = [["memo", "4", "4", v] for v in VALUES]
            return QueryResult(["k", "n", "o", "v"], rows, 50)
        return super().__call__(session, target, sql)


def plain_scan(session):  # noqa: F811
    return profile_table(session, TARGET, SALES, budget_of(10**9)[0], query=FakeAthena())


def test_a_profile_knows_the_fields_of_a_json_column(session):  # noqa: F811
    athena = JsonAthena()
    meter, left = budget_of(10**9)
    profile = profile_table(session, TARGET, SALES, meter, query=athena)
    by_name = {c.name: c for c in profile.columns}
    assert len(athena.json_reads) == 1
    assert [f.name for f in by_name["memo"].json_fields][:3] == ["autopay", "plan.tier", "plan.fee"]
    assert by_name["guid"].json_fields == []
    without = plain_scan(session)
    assert profile.scanned_bytes == without.scanned_bytes + 50
    assert left[0] == 10**9 - profile.scanned_bytes


def test_a_failed_json_sample_leaves_the_columns_text_and_counts_its_scan(session):  # noqa: F811
    athena = JsonAthena(fail=True)
    profile = profile_table(session, TARGET, SALES, budget_of(10**9)[0], query=athena)
    assert athena.json_reads and all(not c.json_fields for c in profile.columns)
    without = plain_scan(session)
    assert profile.status == without.status  # `broken`'s (FakeAthena's), not the JSON read
    assert profile.scanned_bytes == without.scanned_bytes + 7


# --- the catalog, the SQL it reads, the firewall ---------------------------------------

FIELDS = fields_of()
KNOWLEDGE = snapshot(
    [
        table(
            "dw.accounts",
            [
                column("account_id", "string", "identifier"),
                column("attrs", "string", "attribute", json_fields=FIELDS),
                column("balance", "double", "measure"),
            ],
            role="dimension",
        )
    ]
)
DATA = {
    "dw.accounts": [
        ("a1", VALUES[0], 100.0),
        ("a2", VALUES[1], 50.0),
        ("a3", VALUES[2], 70.0),
        ("a4", VALUES[3], 10.0),
        ("a5", "not json", 5.0),
        ("a6", None, 1.0),
    ]
}


def read(sql):
    return sorted(_ran(loaded(KNOWLEDGE, DATA), sql))


def catalog_fields():
    [shown] = [c for c in direct.catalog(KNOWLEDGE)["tables"][0]["columns"] if c["name"] == "attrs"]
    return {f["field"]: f for f in shown["json_fields"]}


def test_the_sql_writer_sees_each_field_with_the_sql_reading_it():
    shown = catalog_fields()
    assert shown["plan.tier"] == {
        "field": "plan.tier",
        "type": "text",
        "values": ["High", "Low"],
        "sql": "JSON_EXTRACT_SCALAR(t.\"attrs\", '$.plan.tier')",
    }
    assert shown["plan.fee"]["sql"].startswith("TRY_CAST(")
    assert fields_shown("attrs", []) == []
    # The rule to read them is sent with them only.
    rule = direct.text("query/direct/json-fields")
    assert rule in direct.system_for(KNOWLEDGE)
    plain = snapshot([table("dw.t", [column("attrs", "string", "attribute")])])
    assert rule not in direct.system_for(plain)
    assert direct.system_for(plain) == direct.system()


def test_the_catalog_sql_filters_groups_and_aggregates_by_a_field():
    shown = catalog_fields()
    tier, fee, autopay, paperless = (
        shown[name]["sql"] for name in ("plan.tier", "plan.fee", "autopay", "paperless")
    )
    grouped = (
        f"SELECT {tier} AS tier, count(*) AS n, sum({fee}) AS fees, sum(t.balance) AS balance "
        f"FROM dw.accounts t WHERE {autopay} = 'Yes' GROUP BY 1"
    )
    assert guard_sql(grouped, source_columns(KNOWLEDGE)) == {"dw.accounts"}
    assert read(grouped) == [("High", 2, 32.5, 170.0), ("Low", 1, 1.5, 10.0)]
    # A boolean field compared as the text it is read as; a text that is no JSON is NULL.
    flagged = f"SELECT count(*) FROM dw.accounts t WHERE {paperless} = 'true'"
    assert read(flagged) == [(2,)]
    unread = f"SELECT count(*) FROM dw.accounts t WHERE {tier} IS NULL"
    assert read(unread) == [(2,)]


def test_a_field_of_a_column_the_person_may_not_see_is_not_read():
    shown = catalog_fields()
    sql = f"SELECT {shown['plan.tier']['sql']}, count(*) FROM dw.accounts t GROUP BY 1"
    scope = DataScope(denied_columns=frozenset({"dw.accounts.attrs"}))
    with pytest.raises(Refused, match=re.escape("dw.accounts.attrs")):
        guard_sql(sql, source_columns(KNOWLEDGE), scope)
    # Nor shown: the knowledge they see holds neither the column nor its fields.
    from core.query.firewall import visible

    seen = visible(KNOWLEDGE, scope)
    assert direct._shows_json_fields(KNOWLEDGE) and not direct._shows_json_fields(seen)
    # A column the knowledge does not hold is not read through a JSON function either.
    with pytest.raises(Refused, match="지식에 없는"):
        guard_sql(
            "SELECT json_extract_scalar(t.secret, '$.a') FROM dw.accounts t",
            source_columns(KNOWLEDGE),
        )


def test_the_fields_are_kept_in_the_knowledge_and_left_out_when_there_are_none():
    stored = KNOWLEDGE.model_dump(mode="json")
    columns = {c["name"]: c for c in stored["tables"][0]["columns"]}
    assert "json_fields" not in columns["balance"]
    assert [f["path"] for f in columns["attrs"]["json_fields"]][:2] == [
        ["autopay"],
        ["plan", "tier"],
    ]
    again = type(KNOWLEDGE).model_validate(stored)
    assert again.tables[0].columns[1].json_fields == FIELDS


# --- the QuerySpec path: each field a column of its table -------------------------------

VIEW = with_field_columns(KNOWLEDGE)


def answered(spec):
    """The spec compiled over the field columns, its SQL let through the firewall over
    the knowledge's own columns, run on DuckDB over the stored rows."""
    plan = compile_plan(VIEW, spec, today_is=TODAY)
    assert guard_sql(plan.sql, source_columns(KNOWLEDGE)) == {"dw.accounts"}
    own, _ = answer_rows(plan, [list(r) for r in _ran(loaded(KNOWLEDGE, DATA), plan.sql)])
    return sorted(own, key=lambda row: [str(v) for v in row]), plan.sql


def test_each_field_is_a_column_of_its_table_on_the_spec_path():
    [accounts] = VIEW.tables
    added = {c.name: c for c in accounts.columns[3:]}
    assert list(added) == ["attrs.autopay", "attrs.plan.tier", "attrs.plan.fee", "attrs.paperless"]
    assert (added["attrs.plan.fee"].type, added["attrs.plan.fee"].role) == ("double", "measure")
    assert added["attrs.plan.tier"].role == "dimension"
    assert added["attrs.plan.tier"].values == ["High", "Low"]
    assert added["attrs.paperless"].values == ["true", "false"]
    assert added["attrs.plan.fee"].values == []  # a number's values are no categories
    # A list is no column; the stored knowledge is unchanged, and is itself without fields.
    assert "attrs.tags" not in added and len(KNOWLEDGE.tables[0].columns) == 3
    plain = snapshot([table("dw.t", [column("a", "string", "attribute")])])
    assert with_field_columns(plain) is plain
    # The field columns are no columns SQL may name, and the SQL writer is not shown them.
    assert source_columns(VIEW)["dw.accounts"] == {"account_id", "attrs", "balance"}
    with pytest.raises(Refused, match="지식에 없는"):
        guard_sql('SELECT t."attrs.plan.tier" FROM dw.accounts t', source_columns(VIEW))
    names = [c["name"] for c in direct.catalog(VIEW)["tables"][0]["columns"]]
    assert names == ["account_id", "attrs", "balance"]
    # The intent model sees them as it sees any column.
    shown = {c["name"]: c for c in intent.catalog(VIEW)["tables"][0]["columns"]}
    assert shown["attrs.plan.tier"]["values"] == ["High", "Low"]


def test_a_spec_groups_filters_and_aggregates_by_fields():
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="dw.accounts", aggregation="count", label="accounts"),
            Measure(table="dw.accounts", column="attrs.plan.fee", aggregation="sum", label="fees"),
            Measure(table="dw.accounts", column="balance", aggregation="sum", label="balance"),
        ],
        dimensions=[Dimension(table="dw.accounts", column="attrs.plan.tier", label="tier")],
        filters=[
            Condition(table="dw.accounts", column="attrs.autopay", op="=", value="Yes"),
        ],
    )
    rows, sql = answered(spec)
    assert rows == [["High", 2, 32.5, 170.0], ["Low", 1, 1.5, 10.0]]
    assert "JSON_EXTRACT_SCALAR(" in sql and "$.plan.tier" in sql and '"attrs.' not in sql


def test_a_number_field_is_compared_as_a_number_and_a_boolean_as_its_text():
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="dw.accounts", column="attrs.plan.fee", aggregation="avg", label="fee")
        ],
        filters=[
            Condition(table="dw.accounts", column="attrs.plan.fee", op=">=", value="3"),
            Condition(table="dw.accounts", column="attrs.paperless", op="=", value="false"),
        ],
    )
    rows, _ = answered(spec)
    assert rows == [[3.0]]
    # Rows whose text is no JSON, or holds no such field, are no group of a value.
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.accounts", aggregation="count", label="accounts")],
        dimensions=[Dimension(table="dw.accounts", column="attrs.paperless", label="paperless")],
    )
    rows, _ = answered(spec)
    assert {r[0]: r[1] for r in rows} == {"false": 1, "true": 2, None: 3}


def test_a_person_kept_from_the_json_column_has_none_of_its_fields_to_ask_by():
    scope = DataScope(denied_columns=frozenset({"dw.accounts.attrs"}))
    seen = with_field_columns(visible(KNOWLEDGE, scope))
    assert [c.name for c in seen.tables[0].columns] == ["account_id", "balance"]
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.accounts", aggregation="count", label="accounts")],
        dimensions=[Dimension(table="dw.accounts", column="attrs.plan.tier", label="tier")],
    )
    with pytest.raises(PlanRefusal):
        compile_plan(seen, spec, today_is=TODAY)


ORDER_FIELDS = json_fields(3, 3, [json.dumps({"channel": c}) for c in ("web", "app", "web")])
ORDERS = snapshot(
    [
        table(
            "dw.orders",
            [
                column("user_id", "string", "identifier"),
                column("ordered_on", "date", "time"),
                column("attrs", "string", "attribute", json_fields=ORDER_FIELDS),
            ],
        )
    ]
)
ORDER_ROWS = {
    "dw.orders": [
        ("u1", date(2026, 7, 1), '{"channel": "web"}'),
        ("u1", date(2026, 7, 3), '{"channel": "web"}'),
        ("u1", date(2026, 7, 9), '{"channel": "app"}'),
        ("u2", date(2026, 7, 2), '{"channel": "web"}'),
        ("u2", date(2026, 7, 6), '{"channel": "web"}'),
    ]
}


def test_rows_read_whole_with_their_gaps_carry_the_json_column_its_fields_are_read_from():
    """A figure of gaps reads every column of its rows again by name (lower_rows.
    _with_gaps): the table's own, the JSON column among them, never its fields."""
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="dw.orders",
                aggregation="avg",
                label="days between orders",
                gap=Gap(by="ordered_on", per="user_id"),
            )
        ],
        dimensions=[Dimension(table="dw.orders", column="attrs.channel", label="channel")],
    )
    plan = compile_plan(with_field_columns(ORDERS), spec, today_is=TODAY)
    assert guard_sql(plan.sql, source_columns(ORDERS)) == {"dw.orders"}
    found, _ = answer_rows(plan, [list(r) for r in _ran(loaded(ORDERS, ORDER_ROWS), plan.sql)])
    # Each order's gap to the user's order before it: web 2 (u1) and 4 (u2), app 6.
    assert sorted(found) == [["app", 6.0], ["web", 3.0]]
