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
from typing import Literal

import pytest
import sqlglot
from hypothesis import given
from hypothesis import strategies as st
from pydantic import BaseModel, ConfigDict
from test_query_semantics import TODAY, _ran, column, loaded, snapshot, table

from core.analysis.json_text import (
    AS_JSON,
    MAX_POSITIONS,
    JsonField,
    field_sql,
    fields_shown,
    json_candidates,
    json_fields,
    json_path,
    sampled,
    written_path,
)
from core.analysis.json_values import measured, number_text, numbers_as_text
from core.analysis.profile import (
    ColumnProfile,
    FieldProfile,
    TableProfile,
    ValueCount,
    json_sample_sql,
)
from core.knowledge.json_columns import field_column, field_of, with_field_columns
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


def test_a_literal_column_and_a_nested_field_with_the_same_name_read_the_literal_column():
    [accounts] = KNOWLEDGE.tables
    physical = column("attrs.plan.fee", "double", "measure")
    accounts = accounts.model_copy(update={"columns": [*accounts.columns, physical]})
    known = snapshot([accounts])
    view = with_field_columns(known)
    for candidate in (known, view, with_field_columns(view)):
        assert physical.name in source_columns(candidate)[accounts.id]
        assert field_of(candidate.tables[0], physical.name) is None
        assert field_of(candidate.tables[0], "attrs.plan.tier") is not None

    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=accounts.id, aggregation="avg", column=physical.name, label="fee")],
    )
    plan = compile_plan(view, spec, today_is=TODAY)
    assert guard_sql(plan.sql, source_columns(known)) == {accounts.id}
    data = {accounts.id: [("A", VALUES[0], 2, 40), ("B", VALUES[1], 5, 60)]}
    assert _ran(loaded(known, data), plan.sql) == [(50.0,)]

    scope = DataScope(denied_columns=frozenset({f"{accounts.id}.{physical.name}"}))
    restricted = with_field_columns(visible(known, scope))
    assert field_of(restricted.tables[0], physical.name) is None
    with pytest.raises(PlanRefusal):
        compile_plan(restricted, spec, today_is=TODAY)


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


# --- each field's values, profiled as a column's are (json_values) ----------------------


def field_profile(path, values, complete=True, rare=()):
    """A field's profile: `values` (value, rows) of the sample, `rare` the partition's."""
    return FieldProfile(
        name="attrs",
        type="varchar",
        path=path,
        non_null=sum(c for _, c in values),
        distinct=len(values),
        values_complete=complete,
        values=[ValueCount(value=v, count=c) for v, c in values],
        rare=[ValueCount(value=v, count=c) for v, c in rare],
    )


def test_a_field_of_text_holding_numbers_is_measured_as_numbers():
    numbers = [("12.5", 3), ("3", 1), ("-0.5", 2), ("1e3", 1), ("0", 4), ("0.25", 1)]
    assert numbers_as_text(field_profile(["fee"], numbers))
    # A placeholder among them (on many rows: a third) leaves them numbers, read NULL.
    many = [(str(i), 1) for i in range(1, 20)]
    assert numbers_as_text(field_profile(["fee"], [*many, ("n/a", 10)]))
    # Few numbers and the placeholder on most rows: as much a code as a number.
    assert not numbers_as_text(field_profile(["fee"], [("1", 1), ("2", 1), ("n/a", 8)]))
    # Not a JSON number's text: a leading zero (a code), a separator, spaces, a sign.
    for written in ("007", "1,000", " 12", "+5", "NaN", "1.", ".5", "0x10"):
        assert not number_text(written), written
    codes = [("007", 2), ("012", 3), ("100", 1)]
    assert not numbers_as_text(field_profile(["code"], codes))
    assert not numbers_as_text(field_profile(["tier"], [("High", 2), ("Low", 1)]))
    assert not numbers_as_text(field_profile(["tier"], []))
    # A sample of many values, not all listed: measured by value (each listed one once).
    sampled = [(str(i), 50) for i in range(95)] + [(f"x{i}", 1) for i in range(5)]
    assert numbers_as_text(field_profile(["qty"], sampled, complete=False))
    assert not numbers_as_text(field_profile(["qty"], sampled[85:], complete=False))


def test_a_field_is_known_by_its_profile():
    text = JsonField(path=["fee"], kind="text", seen=3, values=["12.5", "3"])
    numbers = field_profile(["fee"], [("12.5", 1), ("3", 2)])
    found = measured(text, numbers, ["3", "12.5"])
    assert (found.kind, found.numeric_text, found.values, found.values_complete) == (
        "text",
        True,
        ["3", "12.5"],
        True,
    )
    assert found.reads_number and not text.reads_number
    # Its values not all listed: the objects' few kept, said to be not all.
    unlisted = measured(text, numbers, None)
    assert (unlisted.values, unlisted.values_complete) == (["12.5", "3"], False)
    # A number or a boolean keeps its kind; a field not profiled is as its objects showed.
    flag = JsonField(path=["paperless"], kind="boolean", seen=3, values=["true", "false"])
    flags = field_profile(["paperless"], [("true", 2), ("false", 1)])
    assert measured(flag, flags, ["true", "false"]).kind == "boolean"
    fee = JsonField(path=["fee"], kind="number", seen=3, values=["1"])
    assert measured(fee, field_profile(["fee"], [("1", 1)]), ["1"]).kind == "number"
    assert measured(text, None, None) is text
    # A field never profiled is stored as it was: no `values_complete` written.
    assert {"values_complete", "numeric_text"}.isdisjoint(text.model_dump(mode="json"))
    stored = found.model_dump(mode="json")
    # Its kind stays the JSON's (text): a release knowing no flag reads it as text.
    assert (stored["kind"], stored["numeric_text"], stored["values_complete"]) == (
        "text",
        True,
        True,
    )


def test_the_knowledge_lists_a_fields_values_as_it_lists_a_columns():
    from core.knowledge.assemble import MAX_LISTED_LENGTH, MAX_LISTED_VALUES, _json_fields

    fields = fields_of()
    tiers = [(f"tier {i}", 1) for i in range(15)]
    profile = TableProfile(
        database="dw",
        table="accounts",
        status="profiled",
        columns=[
            ColumnProfile(
                name="attrs",
                type="string",
                non_null=4,
                distinct=4,
                values_complete=False,
                values=[],
                json_fields=fields,
            )
        ],
        json_field_profiles=[
            # Fifteen tiers and one only the partition showed: every one listed.
            field_profile(["plan", "tier"], tiers, rare=[("tier 15", 1)]),
            # More than a column lists.
            field_profile(["plan", "fee"], [(str(i), 1) for i in range(MAX_LISTED_VALUES + 1)]),
            # Free text, not codes.
            field_profile(["paperless"], [("x" * (MAX_LISTED_LENGTH + 1), 1)]),
            # Numbers written as text, all listed.
            field_profile(["autopay"], [("1", 3), ("2", 1)]),
            # Of another column: not this one's.
            field_profile(["tags"], [("a", 1)]).model_copy(update={"name": "other"}),
        ],
    )
    found = {f.name: f for f in _json_fields(profile, "attrs")}
    assert found["plan.tier"].values_complete
    assert found["plan.tier"].values == [*(v for v, _ in tiers), "tier 15"]
    fee = found["plan.fee"]
    assert (fee.kind, fee.values_complete, fee.values) == (
        "number",
        False,
        ["12.5", "3", "20", "1.5"],
    )
    assert found["paperless"].values_complete is False
    assert (found["autopay"].numeric_text, found["autopay"].values) == (True, ["1", "2"])
    # Not profiled: as the objects read whole showed it.
    assert found["tags"] == next(f for f in fields if f.name == "tags")
    assert _json_fields(None, "attrs") == [] and _json_fields(profile, "nothing") == []


def test_a_field_column_lists_the_values_its_profile_measured_whatever_their_number():
    source = column("attrs", "string", "attribute")
    tiers = [f"t{i}" for i in range(20)]
    tier = JsonField(path=["tier"], kind="text", seen=9, values=tiers, values_complete=True)
    assert field_column(source, tier).values == tiers  # past what a sample of objects keeps
    # Measured, not all: none listed, however few were seen.
    few = tier.model_copy(update={"values": ["a", "b"], "values_complete": False})
    assert field_column(source, few).values == []
    # A number's values are listed when measured (what a mapped value is checked against).
    level = JsonField(
        path=["level"], kind="number", seen=9, values=["1", "2"], values_complete=True
    )
    assert (field_column(source, level).role, field_column(source, level).values) == (
        "measure",
        ["1", "2"],
    )
    qty = JsonField(path=["qty"], kind="text", seen=9, values=["5"], numeric_text=True)
    assert (field_column(source, qty).type, field_column(source, qty).role) == ("double", "measure")
    # Not profiled: a text's or a boolean's, when the objects showed fewer than kept of one.
    unprofiled = tier.model_copy(update={"values": ["a", "b"], "values_complete": None})
    assert field_column(source, unprofiled).values == ["a", "b"]


QTY_ROWS = [
    {"qty": "12.5", "grade": "g1"},
    {"qty": "3", "grade": "g2"},
    {"qty": 4, "grade": "g1"},  # a number among the texts
    {"qty": "n/a", "grade": "g2"},  # no number: NULL
    {"qty": "", "grade": "g3"},
    {"grade": "g3"},
]
QTY_FIELDS = [
    measured(
        JsonField(path=["qty"], kind="text", seen=5, values=["12.5", "3", "4", "n/a"]),
        # Nine numbers and a placeholder: numbers (numbers_as_text).
        field_profile(
            ["qty"], [*((str(n), 1) for n in (12.5, 3, 4, 5, 6, 7, 8, 9, 10)), ("n/a", 1)]
        ),
        None,
    ),
    JsonField(
        path=["grade"],
        kind="text",
        seen=6,
        values=[f"g{i}" for i in range(1, 16)],
        values_complete=True,
    ),
]
QTY = snapshot(
    [
        table(
            "dw.orders",
            [
                column("order_id", "string", "identifier"),
                column("attrs", "string", "attribute", json_fields=QTY_FIELDS),
            ],
            role="dimension",
        )
    ]
)
QTY_DATA = {
    "dw.orders": [
        *((f"o{i}", json.dumps(r)) for i, r in enumerate(QTY_ROWS)),
        ("o9", "not json"),
        ("o10", None),
    ]
}


def _qty_answer(spec):
    view = with_field_columns(QTY)
    plan = compile_plan(view, spec, today_is=TODAY)
    assert guard_sql(plan.sql, source_columns(QTY)) == {"dw.orders"}
    rows, _ = answer_rows(plan, [list(r) for r in _ran(loaded(QTY, QTY_DATA), plan.sql)])
    return rows


def test_a_number_written_as_text_is_summed_compared_and_its_others_read_null():
    view = with_field_columns(QTY)
    qty = next(c for c in view.tables[0].columns if c.name == "attrs.qty")
    assert (qty.type, qty.role, qty.values) == ("double", "measure", [])
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="dw.orders", column="attrs.qty", aggregation="sum", label="qty"),
            Measure(table="dw.orders", column="attrs.qty", aggregation="count", label="n"),
        ],
        dimensions=[Dimension(table="dw.orders", column="attrs.grade", label="grade")],
        filters=[Condition(table="dw.orders", column="attrs.qty", op=">", value="3")],
    )
    # 12.5 and 4 of g1 are past 3 (compared as numbers: '12.5' > '3' as text is not).
    assert _qty_answer(spec) == [["g1", 16.5, 2]]
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.orders", column="attrs.qty", aggregation="avg", label="q")],
    )
    assert _qty_answer(spec) == [[pytest.approx(19.5 / 3)]]
    # The SQL writer is shown it as a number, read by that number's SQL.
    [shown] = [c for c in direct.catalog(QTY)["tables"][0]["columns"] if c["name"] == "attrs"]
    qty_shown = next(f for f in shown["json_fields"] if f["field"] == "qty")
    assert qty_shown["type"] == "number" and qty_shown["sql"].startswith("TRY_CAST(")


def test_a_condition_names_a_field_by_any_of_its_measured_values():
    view = with_field_columns(QTY)
    grade = next(c for c in view.tables[0].columns if c.name == "attrs.grade")
    assert len(grade.values) == 15  # every one measured, past what objects read whole keep
    shown = {c["name"]: c for c in intent.catalog(view)["tables"][0]["columns"]}
    assert shown["attrs.grade"]["values"] == grade.values
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.orders", aggregation="count", label="orders")],
        filters=[Condition(table="dw.orders", column="attrs.grade", op="in", value=["g2", "g3"])],
    )
    assert _qty_answer(spec) == [[4]]


# --- paths beyond keys: a tuple's positions, a text holding JSON (json_text.Step) -------

SENSOR_DOCS = [
    {
        "a.b": 1,
        "a": {"b": 20},
        "bands": [1.5, "2", 3, 40],
        "tags": ["x"],
        "grid": [[1, 2], [3, 4]],
        "items": [{"sku": "k1"}, {"sku": "k2"}],
        "flow": json.dumps({"side": "buy", "force": 1.5}),
    },
    {
        "a.b": 2,
        "a": {"b": 30},
        "bands": [2.5, "n/a", None, 50],
        "tags": ["x", "y"],
        "grid": [[5, 6], [7, 8]],
        "items": [{"sku": "k3"}, {"sku": "k4"}],
        "flow": json.dumps({"side": "sell", "force": "2"}),
    },
    {
        "a.b": 3,
        "a": {"b": 40},
        "bands": [],
        "tags": [],
        "series": list(range(12)),
        "grid": [[9, 10], [11, 12]],
        "items": [{"sku": "k5"}, {"sku": "k6"}],
        "flow": "no JSON here",
    },
]
SENSOR_FIELDS = json_fields(3, 3, [json.dumps(d) for d in SENSOR_DOCS])


def test_a_key_holding_a_dot_and_the_nested_key_its_name_would_be_are_two_fields():
    found = {f.name: f for f in SENSOR_FIELDS}
    assert found['["a.b"]'].path == ["a.b"] and found["a.b"].path == ["a", "b"]
    view = with_field_columns(SENSORS)
    names = [c.name for c in view.tables[0].columns]
    assert 'env["a.b"]' in names and "env.a.b" in names
    assert field_of(view.tables[0], 'env["a.b"]')[1].path == ["a.b"]
    assert field_of(view.tables[0], "env.a.b")[1].path == ["a", "b"]
    assert field_sql("env", found['["a.b"]']) == (
        'TRY_CAST(JSON_EXTRACT_SCALAR("env", \'$["a.b"]\') AS DOUBLE)'
    )
    assert field_sql("env", found["a.b"]) == (
        "TRY_CAST(JSON_EXTRACT_SCALAR(\"env\", '$.a.b') AS DOUBLE)"
    )


_KEYS = st.text(alphabet='ab.[]"->3 ', max_size=4)
_STEPS = st.lists(st.one_of(_KEYS, st.integers(0, 12), st.just(AS_JSON)), max_size=5)


@given(st.lists(st.tuples(_KEYS, _STEPS), min_size=2, max_size=6))
def test_no_two_paths_share_a_name(paths):
    """A name is one path (json_text.path_name), whatever its keys hold."""
    known = []
    for first, rest in paths:
        path = [first, *rest]
        try:
            known.append(JsonField(path=path, kind="text", seen=1))
        except ValueError:
            continue  # a text read as JSON read into nothing
    by_name: dict[str, list] = {}
    for f in known:
        by_name.setdefault(f.name, []).append(f.path)
    assert all(len({json.dumps(written_path(p)) for p in held}) == 1 for held in by_name.values())


def test_a_tuples_positions_are_fields_and_a_collections_are_none():
    found = {f.name: f for f in SENSOR_FIELDS}
    # One length (four) in every row holding a value: a tuple, each position a field.
    assert [found[f"bands[{i}]"].path for i in range(4)] == [["bands", i] for i in range(4)]
    assert found["bands[0]"].kind == "number" and found["bands[0]"].values == ["1.5", "2.5"]
    # A number in one row and a text in another: text, as for a key.
    assert found["bands[1]"].kind == "text" and found["bands[3]"].seen == 2
    assert found["bands"].kind == "array"  # the list itself, as before
    # A list of no one length, and one past MAX_POSITIONS: no positions.
    assert not any(n.startswith(("tags[", "series[")) for n in found)
    assert found["tags"].kind == "array" and found["series"].kind == "array"
    # A list of lists, and a list of objects.
    assert found["grid[1][0]"].path == ["grid", 1, 0] and found["grid[1][0]"].values[:1] == ["3"]
    assert found["items[1].sku"].path == ["items", 1, "sku"]
    # Those of keys only first, then those beyond.
    kinds = [f.path == f.keys for f in SENSOR_FIELDS]
    assert kinds == sorted(kinds, reverse=True)
    # One row is no convention; a list in some rows and a value in others has no positions.
    once = [json.dumps({"p": [1, 2]}), json.dumps({"q": 1})]
    assert [f.name for f in fields_of(once)] == ["p", "q"]
    mixed = [json.dumps({"p": [1, 2]}), json.dumps({"p": [3, 4]}), json.dumps({"p": 5})]
    assert [f.name for f in fields_of(mixed)] == []
    # A tuple of MAX_POSITIONS is one; a position counts toward the depth.
    longest = [json.dumps({"p": list(range(MAX_POSITIONS))})] * 2
    assert len(fields_of(longest)) == MAX_POSITIONS + 1
    deep = [json.dumps({"a": {"b": {"c": [[1, 2], [3, 4]]}}})] * 2
    assert [f.name for f in fields_of(deep)] == ["a.b.c", "a.b.c[0]", "a.b.c[1]"]


def test_a_text_holding_a_json_object_is_read_into():
    found = {f.name: f for f in SENSOR_FIELDS}
    side = found["flow->side"]
    assert side.path == ["flow", AS_JSON, "side"] and side.values == ["buy", "sell"]
    assert found["flow"].kind == "text"  # the text itself, as before
    assert found["flow->force"].kind == "text"  # 1.5 and "2": numeric_text, once profiled
    assert field_sql("env", side, "t") == (
        "JSON_EXTRACT_SCALAR(JSON_EXTRACT_SCALAR(t.\"env\", '$.flow'), '$.side')"
    )
    # Stored as JSON writes it, and read back the same.
    assert written_path(side.path) == ["flow", {"parse": "json"}, "side"]
    assert JsonField.model_validate(side.model_dump(mode="json")) == side
    # A text read as JSON is read on into: never last, never twice.
    for path in (["flow", AS_JSON], ["flow", AS_JSON, AS_JSON, "x"], [AS_JSON, "x"], [0]):
        with pytest.raises(ValueError):
            JsonField(path=path, kind="text", seen=1)


def test_a_position_reads_only_a_list_and_a_key_of_digits_only_what_is_no_list():
    """Trino's JSONPath reads `[3]` of an object's key "3", and `["3"]` of a list's fourth
    value (JsonExtract's ObjectFieldJsonExtractor); the SQL asks first which it holds."""
    position = JsonField(path=["bands", 3], kind="number", seen=1)
    assert field_sql("env", position) == (
        "TRY_CAST(CASE WHEN NOT JSON_ARRAY_LENGTH(JSON_EXTRACT(\"env\", '$.bands')) IS NULL "
        "THEN JSON_EXTRACT_SCALAR(\"env\", '$.bands[3]') END AS DOUBLE)"
    )
    digits = JsonField(path=["by_year", "2024"], kind="number", seen=1)
    assert field_sql("env", digits) == (
        "TRY_CAST(CASE WHEN JSON_ARRAY_LENGTH(JSON_EXTRACT(\"env\", '$.by_year')) IS NULL "
        'THEN JSON_EXTRACT_SCALAR("env", \'$.by_year["2024"]\') END AS DOUBLE)'
    )
    # A key Integer.parseInt reads no position of (a negative, a word) needs no guard.
    for key in ("-3", "3a", "x"):
        assert "CASE" not in field_sql("env", JsonField(path=[key], kind="text", seen=1))
    for key in ("+3", "-0", "٣", "007"):
        assert "CASE" in field_sql("env", JsonField(path=[key], kind="text", seen=1))
    with pytest.raises(ValueError):
        JsonField(path=["bands", -1], kind="number", seen=1)


SENSORS = snapshot(
    [
        table(
            "dw.sensors",
            [
                column("sensor_id", "string", "identifier"),
                column("env", "string", "attribute", json_fields=SENSOR_FIELDS),
            ],
            role="dimension",
        )
    ]
)
SENSOR_ROWS = {
    "dw.sensors": [
        ("s1", json.dumps(SENSOR_DOCS[0])),
        ("s2", json.dumps(SENSOR_DOCS[1])),
        ("s3", json.dumps(SENSOR_DOCS[2])),
        # Keys "0" and "3" where the tuple is; the list of lists an object.
        ("s4", json.dumps({"bands": {"0": 7, "3": 9}, "grid": {"1": [5]}, "flow": {"side": "x"}})),
        ("s5", json.dumps([1, 2, 3, 4])),
        ("s6", "not json"),
        ("s7", None),
    ]
}


def sensors(spec):
    plan = compile_plan(with_field_columns(SENSORS), spec, today_is=TODAY)
    assert guard_sql(plan.sql, source_columns(SENSORS)) == {"dw.sensors"}
    own, _ = answer_rows(plan, [list(r) for r in _ran(loaded(SENSORS, SENSOR_ROWS), plan.sql)])
    return sorted(own, key=lambda row: [str(v) for v in row])


def test_a_spec_reads_positions_and_json_texts_null_where_a_row_holds_none():
    by_sensor = Dimension(table="dw.sensors", column="sensor_id", label="sensor")

    def each(name):
        spec = QuerySpec(
            answerable=True,
            measures=[Measure(table="dw.sensors", column=name, aggregation="max", label="v")],
            dimensions=[by_sensor],
        )
        return {r[0]: r[1] for r in sensors(spec) if r[1] is not None}

    # In range; past a row's end, an object's key "3", JSON null: none.
    assert each("env.bands[0]") == {"s1": 1.5, "s2": 2.5}
    assert each("env.bands[3]") == {"s1": 40.0, "s2": 50.0}
    assert each("env.grid[1][0]") == {"s1": 3.0, "s2": 7.0, "s3": 11.0}
    # 1.5 and "2": a text (numeric_text once its profile measures it), read as written.
    assert each("env.flow->force") == {"s1": "1.5", "s2": "2"}
    side = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.sensors", aggregation="count", label="n")],
        dimensions=[Dimension(table="dw.sensors", column="env.flow->side", label="side")],
    )
    assert sensors(side) == [[None, 5], ["buy", 1], ["sell", 1]]
    # Text that is no number in a number's position fails its cast: NULL, never an error.
    failed = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.sensors", aggregation="count", label="n")],
        filters=[Condition(table="dw.sensors", column="env.bands[2]", op=">", value="0")],
    )
    assert sensors(failed) == [[1]]


def list_rows_refused():
    """A spec counting a list's values as rows (json.list_rows: test_plan_check)."""
    view = with_field_columns(SENSORS)
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.sensors", aggregation="count", label="n")],
        dimensions=[Dimension(table="dw.sensors", column="env.tags", label="tag")],
    )
    return [(spec, view)]


def test_a_spec_counting_a_lists_values_as_rows_is_refused_by_its_own_code():
    [(spec, view)] = list_rows_refused()
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(view, spec, today_is=TODAY)
    assert refused.value.code == "json.list_rows"
    # A position past what the knowledge holds is no column, as any name it does not hold.
    unknown = spec.model_copy(
        update={"dimensions": [Dimension(table="dw.sensors", column="env.tags[0]", label="t")]}
    )
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(view, unknown, today_is=TODAY)
    assert refused.value.code == "column.unknown"


def test_the_sql_writer_sees_positions_and_json_texts_with_the_sql_reading_them():
    [shown] = [c for c in direct.catalog(SENSORS)["tables"][0]["columns"] if c["name"] == "env"]
    fields = {f["field"]: f for f in shown["json_fields"]}
    assert fields["bands[3]"]["type"] == "number" and "'$.bands[3]'" in fields["bands[3]"]["sql"]
    assert fields["flow->side"]["sql"].count("JSON_EXTRACT_SCALAR(") == 2
    assert fields['["a.b"]']["sql"] != fields["a.b"]["sql"]
    # Read only through the column it is a field of, which the firewall checks.
    sql = f"SELECT {fields['bands[3]']['sql']} FROM dw.sensors t"
    assert guard_sql(sql, source_columns(SENSORS)) == {"dw.sensors"}
    scope = DataScope(denied_columns=frozenset({"dw.sensors.env"}))
    with pytest.raises(Refused, match=re.escape("dw.sensors.env")):
        guard_sql(sql, source_columns(SENSORS), scope)
    seen = with_field_columns(visible(SENSORS, scope))
    assert [c.name for c in seen.tables[0].columns] == ["sensor_id"]
    # Its field columns' descriptions say a position counts from 0.
    view = with_field_columns(SENSORS)
    band = next(c for c in view.tables[0].columns if c.name == "env.bands[3]")
    assert band.source_description.endswith("(a list's positions counted from 0)")


# --- the stored form: what a release reading keys only reads ---------------------------


class _KeysOnlyField(BaseModel):
    """A field as a release from before paths beyond keys reads it."""

    path: list[str]
    kind: Literal["text", "number", "boolean", "array"]
    seen: int
    values: list[str] = []
    values_complete: bool | None = None
    numeric_text: bool = False


class _KeysOnlyColumn(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    json_fields: list[_KeysOnlyField] = []


def test_fields_beyond_keys_are_written_apart_and_read_back_whole():
    source = column("env", "string", "attribute", json_fields=SENSOR_FIELDS)
    stored = source.model_dump(mode="json")
    # A release reading keys only reads every field it can, and keeps the rest as it was.
    old = _KeysOnlyColumn.model_validate(stored)
    assert [f.path for f in old.json_fields] == [f.path for f in SENSOR_FIELDS if f.path == f.keys]
    assert old.model_extra["json_fields_beyond_keys"] == stored["json_fields_beyond_keys"]
    # This release reads both back as one list, in its order.
    again = type(source).model_validate(json.loads(json.dumps(old.model_dump(mode="json"))))
    assert again.json_fields == SENSOR_FIELDS
    assert type(source).model_validate(stored) == source
    # Knowledge from before (keys only): read as it was, and written as it was.
    keys = column("env", "string", "attribute", json_fields=FIELDS)
    assert "json_fields_beyond_keys" not in keys.model_dump(mode="json")
    # A profile alike: its fields and its fields' profiles.
    profile = TableProfile(
        database="dw",
        table="sensors",
        status="profiled",
        columns=[
            ColumnProfile(
                name="env",
                type="string",
                non_null=3,
                distinct=3,
                values_complete=False,
                values=[],
                json_fields=SENSOR_FIELDS,
                json_beyond_keys_read=True,
            )
        ],
        json_field_profiles=[field_profile(["bands", 3], [("40", 1)]), field_profile(["a"], [])],
    )
    written = profile.model_dump(mode="json")
    assert [p["path"] for p in written["json_field_profiles"]] == [["a"]]
    assert [p["path"] for p in written["json_field_profiles_beyond_keys"]] == [["bands", 3]]
    assert TableProfile.model_validate_json(profile.model_dump_json()) == profile
