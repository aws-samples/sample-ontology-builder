"""Ontop writes an xsd:decimal as DECIMAL(38, 18) and a figure computed from one as
text (CAST(… AS VARCHAR)): two such decimals multiplied overflow (a scale of 36), and a
share comes back as a string no comparison reads as a number. Its SQL is read with a
decimal column as the column's own decimal (exact to the answer's rows), a decimal
divided or averaged and any other value as DOUBLE, a computed figure as the number it
is."""

from decimal import Decimal

import duckdb
import sqlglot
from test_query_semantics import column, loaded, snapshot, table

from core.knowledge.ontop_rows import expand, relation_name, relation_schema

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


PRICES = table(
    "lab.prices",
    [
        column("item", "string", "identifier"),
        column("price", "decimal(10,2)", "measure"),
        column("rate", "decimal(10,2)", "measure"),
        column("qty", "bigint", "measure"),
    ],
    grain_columns=["item"],
    key_columns=["item"],
    key_verified=True,
)
KNOWN = snapshot([PRICES])
PRICE_ROWS = {
    "lab.prices": [
        ("a", Decimal("0.10"), Decimal("1.50"), 3),
        ("b", Decimal("0.20"), Decimal("0.50"), 1),
    ]
}


def _decimal(value: str) -> str:
    return f'CAST(r1."{value}" AS DECIMAL(38, 18))'


def test_a_decimal_column_is_its_own_decimal_through_to_the_rows():
    """0.10 + 0.20 is 0.30, not the 0.30000000000000004 two doubles add up to; a product
    of decimals is exact; a quotient and an average are taken in DOUBLE."""
    price, rate, qty = _decimal("price"), _decimal("rate"), _decimal("qty")
    sql = (
        f'SELECT SUM({price}) AS "total", SUM(({price} * {rate})) AS "weighted", '
        f'AVG({price}) AS "mean", SUM(({price} / {qty})) AS "per" '
        f'FROM "{relation_schema(KNOWN)}"."{relation_name(PRICES)}" r1'
    )
    expanded = expand(sql, KNOWN).sql
    assert "DECIMAL(38, 18)" not in expanded
    tree = sqlglot.parse_one(expanded, dialect="trino")
    doubled = sorted(
        c.this.sql(dialect="trino")
        for c in tree.find_all(sqlglot.exp.Cast)
        if c.to.sql(dialect="trino") == "DOUBLE"
    )
    assert doubled == ['r1."price"', 'r1."price"', 'r1."qty"']
    [duck] = sqlglot.transpile(expanded, read="trino", write="duckdb")
    [(total, weighted, mean, per)] = loaded(KNOWN, PRICE_ROWS).sql(duck).fetchall()
    assert (str(total), str(weighted)) == ("0.30", "0.2500")
    assert abs(mean - 0.15) < 1e-12 and abs(per - (0.1 / 3 + 0.2)) < 1e-12
