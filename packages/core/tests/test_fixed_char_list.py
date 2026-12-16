import duckdb
import pytest
from test_query_semantics import column, snapshot, table
from trino_duckdb import to_duckdb

from core.query.fixed_char_list import displayed

ASK = "Give me the supplier IDs as a single comma-separated string."
SQL = """SELECT ARRAY_JOIN(ARRAY_AGG(q.code ORDER BY q.n), ',') AS ids
FROM (SELECT t.id AS code,t.n FROM demo.items t) q"""


def known(kind="char(8)", description="", key=True):
    c = column("id", kind, "identifier").model_copy(update={"description": description})
    return snapshot(
        [
            table(
                "demo.items",
                [c, column("n", "bigint", "measure")],
                key_columns=["id"] if key else [],
            )
        ]
    )


def test_trims_only_trailing_ascii_padding_at_display_and_keeps_order():
    sql = displayed(SQL, ASK, known())
    assert sql != SQL
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA demo")
        db.execute("CREATE TABLE demo.items(id VARCHAR,n INTEGER)")
        db.executemany("INSERT INTO demo.items VALUES (?,?)", [(" B  ", 2), ("A\t ", 1)])
        assert db.execute(to_duckdb(sql)).fetchone()[0] == "A\t,  B"
        assert db.execute("SELECT id FROM demo.items ORDER BY n").fetchall() == [
            ("A\t ",),
            (" B  ",),
        ]


@pytest.mark.parametrize(
    "q",
    [
        "List the supplier names as a single comma-separated string.",
        "Give me the raw supplier IDs as a single comma-separated string.",
        "Give me the supplier IDs as a single comma-separated string without spaces.",
        "Do not give me the supplier IDs as a single comma-separated string.",
    ],
)
def test_preserves_unrelated_or_explicit_format(q):
    assert displayed(SQL, q, known()) == SQL


def test_requires_physical_fixed_width_key_and_plain_column_lineage():
    assert displayed(SQL, ASK, known("varchar")) == SQL
    assert displayed(SQL, ASK, known(key=False)) == SQL
    assert displayed(SQL, ASK, known("string", "A CHAR(8) primary key for the supplier")) != SQL
    altered = SQL.replace("t.id AS code", "upper(t.id) AS code")
    assert displayed(altered, ASK, known()) == altered
