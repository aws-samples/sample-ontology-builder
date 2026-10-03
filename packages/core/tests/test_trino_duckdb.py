"""The tests' executor (trino_duckdb.py) translates each construct one way, whatever
surrounds it: a rewrite of a node keeps the rewrites of the nodes under it."""

import duckdb
import pytest
from trino_duckdb import to_duckdb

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
