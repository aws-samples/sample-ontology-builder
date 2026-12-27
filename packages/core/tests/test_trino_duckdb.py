"""The tests' executor (trino_duckdb.py) translates each construct one way, whatever
surrounds it: a rewrite of a node keeps the rewrites of the nodes under it."""

import duckdb
import pytest
from trino_duckdb import TypeMismatch, to_duckdb

ROWS = "(VALUES (1, 'a'), (5, 'a'), (9, 'a'), (2, 'b'), (8, 'b')) AS t(x, g)"


@pytest.mark.parametrize(
    "figure",
    [
        "APPROX_PERCENTILE(x, 1, 0.9, 0.0001)",
        # The plan writes the figure cast to its declared type: the cast's own rewrite
        # (rounding) must keep the percentile's.
        "CAST(APPROX_PERCENTILE(x, 1, 0.9, 0.0001) AS BIGINT)",
        "CAST(APPROX_PERCENTILE(x, 0.9) AS INTEGER)",
    ],
)
def test_a_percentile_is_the_value_at_its_rank_whatever_surrounds_it(figure):
    translated = to_duckdb(f"SELECT g, {figure} AS p FROM {ROWS} GROUP BY g ORDER BY g")
    assert "APPROX_QUANTILE" not in translated.upper()
    # Rank floor(0.9 * n) of the sorted values: a's third of three, b's second of two.
    assert duckdb.connect().execute(translated).fetchall() == [("a", 9), ("b", 8)]


@pytest.mark.parametrize(
    "written",
    [
        "CASE WHEN x > 5 THEN '0' ELSE CAST(x AS DOUBLE) END",
        "CASE WHEN x > 5 THEN x / 2.0 WHEN x > 1 THEN '0' END",
        "IF(x > 5, '0', x * 2)",
        "COALESCE(CAST(x AS BIGINT), '0')",
        "AVG(CASE WHEN x > 5 THEN '0' ELSE (CASE WHEN x > 1 THEN NULL ELSE 1.5 END) END)",
        "CAST(CASE WHEN x > 5 THEN '0' ELSE (x + 1) END AS BIGINT)",
        "COALESCE(CAST(g AS VARCHAR), 0)",
    ],
)
def test_values_of_two_types_are_refused_as_trino_refuses_them(written):
    """DuckDB reads the text as the number, and so gave an answer no warehouse gives: SQL made
    of `IF(?x < 0, 0, ?x)`, whose 0 it writes '0' (2026-12-27: 20 of 4,004 stored answers)."""
    with pytest.raises(TypeMismatch, match="TYPE_MISMATCH"):
        to_duckdb(f"SELECT {written} AS v FROM {ROWS}")


@pytest.mark.parametrize(
    "written",
    [
        "CASE WHEN x > 5 THEN 0 ELSE CAST(x AS DOUBLE) END",
        "CASE WHEN g = 'a' THEN 'first' WHEN g = 'b' THEN g ELSE CAST(x AS VARCHAR) END",
        "CASE WHEN g = '0' THEN 1 ELSE 2.5 END",
        "IF(x > 5, NULL, 'low')",
        "COALESCE(NULLIF(g, 'a'), 'none')",
        "COALESCE(SUM(x), 0)",
        # Its type is the column's, which is not known here.
        "CASE WHEN x > 5 THEN '0' ELSE g END",
    ],
)
def test_values_of_one_type_run(written):
    grouped = " GROUP BY g" if "SUM(" in written else ""
    duckdb.connect().execute(to_duckdb(f"SELECT {written} AS v FROM {ROWS}{grouped}")).fetchall()


def test_a_rewrite_inside_a_percentile_is_kept_too():
    """A percentile of hours between two times: the hours are counted as Trino counts them
    (complete units, DATESUB) inside the percentile's own rewrite, not as DuckDB's
    date_diff counts the boundaries crossed."""
    translated = to_duckdb(
        "SELECT APPROX_PERCENTILE(DATE_DIFF('hour', a, b), 1, 0.5, 0.0001) FROM "
        "(VALUES (TIMESTAMP '2026-07-01 00:30:00', TIMESTAMP '2026-07-01 01:10:00')) AS t(a, b)"
    )
    assert "DATESUB" in translated.upper() and "DATE_DIFF" not in translated.upper()
    # 40 minutes: no complete hour (date_diff would say 1, an hour boundary crossed).
    assert duckdb.connect().execute(translated).fetchall() == [(0,)]


def test_an_array_whose_first_item_asks_of_other_rows_is_an_array():
    """Trino's ARRAY[...] of an item kept where another table has rows: a first or last value held
    by a condition on that table is written so (definition table measure.first_last)."""
    db = duckdb.connect()
    db.sql("CREATE TABLE kept AS SELECT 1 AS id")
    db.sql("CREATE TABLE seen AS SELECT * FROM (VALUES (1, 5), (2, 7)) t(id, n)")
    item = "CASE WHEN EXISTS (SELECT 1 FROM kept AS k WHERE k.id = s.id) THEN s.n END"
    sql = f"SELECT ARRAY[{item}, s.n], ARRAY[s.n] FROM seen AS s ORDER BY s.id"
    assert db.sql(to_duckdb(sql)).fetchall() == [([5, 5], [5]), ([None, 7], [7])]
