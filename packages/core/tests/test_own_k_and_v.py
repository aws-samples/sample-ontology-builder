"""A table whose own columns are named `k` and `v`, as a table of settings often is, is read as any
other: the queries that turn a table's columns into rows call them that too."""

import duckdb
import pytest

from core.analysis.athena import QueryResult
from core.analysis.link_columns import Column as LinkColumn
from core.analysis.link_sketches import lookup_sql, sketch_sql
from core.analysis.profile import (
    ROWS_KEY,
    ColumnProfile,
    json_sample_sql,
    profile_sql,
    rare_values_sql,
)
from core.sources.catalog import Column, Table

from test_value_fills import on_duck, profile_of  # isort: skip

SETTING = Table(
    database="d",
    name="setting",
    columns=[Column(name=n, type="string") for n in ("k", "v", "note")],
)
ROWS = [(f"key {i % 3}", f"{i}", "seen" if i % 2 else None) for i in range(12)]


@pytest.fixture
def settings():
    con = duckdb.connect()
    con.execute("CREATE SCHEMA d; CREATE TABLE d.setting (k TEXT, v TEXT, note TEXT)")
    con.executemany("INSERT INTO d.setting VALUES (?, ?, ?)", ROWS)
    yield con
    con.close()


def _read(con, sql: str) -> QueryResult:
    """The query on DuckDB. Every value is kept here whatever its hash: its length stands for it."""
    code = sql.replace("from_big_endian_64(substr(md5(to_utf8(v)), 1, 8))", "length(v)")
    code = code.replace("md5(to_utf8(v))", "md5(v)").replace(ROWS_KEY, "every row")
    cursor = con.execute(on_duck(code))
    rows = [[None if v is None else str(v) for v in row] for row in cursor.fetchall()]
    return QueryResult([c[0] for c in cursor.description], rows, 0)


def test_such_a_table_is_profiled_as_any_other(settings):
    found, asked = profile_of(settings, table=SETTING)
    assert found.status == "profiled" and [c.name for c in found.columns] == ["k", "v", "note"]
    [k, v, note] = found.columns
    assert sorted(k.listed()[i].value for i in range(3)) == ["key 0", "key 1", "key 2"]
    assert (k.non_null, v.distinct, note.non_null) == (12, 12, 6)
    # Asked once for them all: none was refused, and asked again without the others.
    assert sum("AS frequent" in sql for sql in asked) == 1


def test_each_query_that_turns_its_columns_into_rows_reads_it(settings):
    columns = ["k", "v", "note"]
    texts = profile_sql(SETTING, "", columns, sample_rows=50, per_column=10)
    counted = {row[0]: (row[1], row[2]) for row in _read(settings, texts).rows}
    assert {name: counted[name] for name in columns} == {
        "k": ("3", "12"),
        "v": ("12", "12"),
        "note": ("1", "6"),
    }
    rare = _read(settings, rare_values_sql(SETTING, "", columns)).rows
    assert ["note", "seen", "6"] in rare and ["k", "key 1", "4"] in rare
    settings.execute("""UPDATE d.setting SET v = '{"a": ' || v || '}'""")
    held = _read(settings, json_sample_sql(SETTING, "", columns, 100.0)).rows
    assert {(row[0], row[1], row[2]) for row in held} == {("v", "12", "12")} and len(held) == 12


def test_its_values_are_met_with_those_of_other_tables(settings):
    named = [
        LinkColumn(
            database="d",
            table="setting",
            name=name,
            profile=ColumnProfile(
                name=name, type="string", non_null=12, distinct=12, values_complete=False, values=[]
            ),
            sample_rows=12,
            table_rows=12,
            complete=False,
            values=set(),
        )
        for name in ("k", "v")
    ]
    kept = _read(settings, sketch_sql("d", "setting", "", named)).rows
    assert sorted(value for name, value in kept if name == "k") == ["key 0", "key 1", "key 2"]
    assert len([value for name, value in kept if name == "v"]) == 12
    met = _read(settings, lookup_sql("d", "setting", "", named, ["key 1", "7", "none"])).rows
    assert sorted(met) == [["k", "key 1"], ["v", "7"]]
