"""Ontop writes an xsd:decimal as DECIMAL(38, 18) and a figure computed from one as
text (CAST(… AS VARCHAR)): two such decimals multiplied overflow (a scale of 36), and a
share comes back as a string no comparison reads as a number. Its SQL is read with them
as DOUBLE, a computed figure as the number it is."""

import duckdb
import sqlglot
from test_query_semantics import snapshot

from knoria_core.knowledge.ontop_rows import expand

ONTOP = (
    'SELECT r1."g" AS "g", CASE WHEN NOT (COUNT(DISTINCT r1."p") = 0.0) THEN '
    "CAST(((CAST(COUNT(*) AS DECIMAL(38, 18)) * CAST(1.0 AS DECIMAL(38, 18))) / "
    'CAST(COUNT(DISTINCT r1."p") AS DECIMAL(38, 18))) AS VARCHAR) ELSE NULL END AS "v0", '
    'CAST(r1."g" AS VARCHAR) AS "code" FROM t AS r1 GROUP BY r1."g"'
)


def test_ontop_s_decimals_are_doubles_and_a_computed_figure_is_a_number():
    sql = expand(ONTOP, snapshot([])).sql
    assert "DECIMAL(38, 18)" not in sql
    # The figure is a number; a column cast to text for itself stays text.
    tree = sqlglot.parse_one(sql, dialect="trino")
    casts = [c.to.sql(dialect="trino") for c in tree.find_all(sqlglot.exp.Cast)]
    assert casts.count("VARCHAR") == 1
    db = duckdb.connect()
    db.execute("CREATE TABLE t (g VARCHAR, p VARCHAR)")
    db.executemany("INSERT INTO t VALUES (?, ?)", [("a", "x"), ("a", "y"), ("a", "x")])
    [duck] = sqlglot.transpile(sql, read="trino", write="duckdb")
    [(group, ratio, code)] = db.sql(duck).fetchall()
    assert (group, ratio, code) == ("a", 1.5, "a")
