"""A condition tested for being so (IS TRUE, IS NOT TRUE, IS FALSE, IS NOT FALSE) keeps the
rows it is unknown of where it says so, in what runs: Trino has no such test, and `NOT x`,
which the parser writes for `x IS NOT TRUE`, drops them (query/truth_tests.py)."""

import sys
from datetime import date
from pathlib import Path

import duckdb
import pytest

from core.analysis.athena import QueryResult
from core.query.direct import answer_directly
from core.query.explore import admitted
from core.query.ontop_head import projected
from core.query.truth_tests import truth_tests

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel
from trino_duckdb import to_duckdb

# Every pair of what two flags and a number can hold, a value or none.
ROWS = [
    (f, g, n) for f in (True, False, None) for g in (True, False, None) for n in (None, 1, 2, 3)
]
TESTED = ["f", "(n > 1)", "(f AND n > 1)", "(f OR g)", "(NOT f)", "((n > 1) IS NOT TRUE)"]
TESTS = ["IS TRUE", "IS NOT TRUE", "IS FALSE", "IS NOT FALSE"]
PLACES = [
    "SELECT id FROM t WHERE {}",
    "SELECT id FROM t WHERE NOT ({})",
    "SELECT id FROM t WHERE g AND {} OR n = 3",
    "SELECT id, {} AS so FROM t",
    "SELECT id, CASE WHEN {} THEN 1 ELSE 0 END AS so FROM t",
    "SELECT COUNT(*) FILTER (WHERE {}) AS so FROM t",
]


def _on_duck(sql: str) -> list[tuple]:
    con = duckdb.connect()
    con.execute("CREATE TABLE t (id INTEGER, f BOOLEAN, g BOOLEAN, n INTEGER)")
    con.executemany("INSERT INTO t VALUES (?, ?, ?, ?)", [(i, *r) for i, r in enumerate(ROWS)])
    return sorted(con.execute(sql).fetchall(), key=repr)


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("test", TESTS)
@pytest.mark.parametrize("tested", TESTED)
def test_what_a_truth_test_keeps_is_what_it_keeps_where_the_engine_has_one(tested, test, place):
    """DuckDB has IS NOT TRUE as it is written: the SQL as Trino can run it keeps its rows."""
    written = place.format(f"{tested} {test}")
    assert _on_duck(to_duckdb(truth_tests(written))) == _on_duck(written)


@pytest.mark.parametrize(
    ("sql", "read"),
    [
        ("SELECT 1 FROM t WHERE x IS NOT TRUE", "x IS DISTINCT FROM TRUE"),
        ("SELECT 1 FROM t WHERE NOT x IS TRUE", "x IS DISTINCT FROM TRUE"),
        ("SELECT 1 FROM t WHERE x IS TRUE", "x IS NOT DISTINCT FROM TRUE"),
        ("SELECT 1 FROM t WHERE x IS FALSE", "x IS NOT DISTINCT FROM FALSE"),
        ("SELECT 1 FROM t WHERE x IS NOT FALSE", "x IS DISTINCT FROM FALSE"),
        ("SELECT 1 FROM t WHERE (a = 1 OR b) IS NOT TRUE", "(a = 1 OR b) IS DISTINCT FROM TRUE"),
        ("SELECT 1 FROM t WHERE a LIKE 'x' IS NOT TRUE", "(a LIKE 'x') IS DISTINCT FROM TRUE"),
        (
            "SELECT 1 FROM t WHERE (x IS NOT TRUE) IS FALSE",
            "(x IS DISTINCT FROM TRUE) IS NOT DISTINCT FROM FALSE",
        ),
    ],
)
def test_a_truth_test_is_written_as_trino_has_it(sql, read):
    assert truth_tests(sql) == f"SELECT 1 FROM t WHERE {read}"


@pytest.mark.parametrize(
    "sql",
    [
        "select 1 from t where x is null and y is not null",
        "select 1 from t where not x and y",
        "select 1 from t where x is distinct from true",
        "select 'is not true' as said from t",
        "select ( from",
    ],
)
def test_sql_with_no_truth_test_is_left_as_written(sql):
    assert truth_tests(sql) == sql


WRITTEN = (
    "SELECT COUNT(*) AS n FROM dw.sales WHERE (country_cd = 'KR') IS NOT TRUE "
    "AND country_cd NOT LIKE 'J%'"
)
KEPT = "(country_cd = 'KR') IS DISTINCT FROM TRUE"


def test_the_sql_path_runs_the_test_as_written():
    model = FakeModel({"answerable": True, "sql": WRITTEN, "reason": "r"})
    ran: list[str] = []

    def run(table, sql, *checked):
        ran.append(sql)
        return QueryResult(["n"], [["3"]], 0)

    answer_directly(
        "한국이 아닌 매출 건수", SNAPSHOT, client=model, model_id="m", run_sql=run,
        today=date(2026, 9, 30),
    )  # fmt: skip
    assert len(ran) == 1 and KEPT in ran[0]


def test_a_look_at_the_data_runs_the_test_as_written():
    sql, _, _ = admitted(SNAPSHOT, "한국이 아닌 매출 건수", WRITTEN)
    assert KEPT in sql


def test_what_ontop_says_of_a_condition_is_said_where_it_is_unknown_too():
    """A value bound where a condition does not hold: with v1 empty it does not."""
    head = (
        "ans1(n)\nCONSTRUCT [n] [n/RDF(v0,IF_ELSE_NULL(NOT(IS_TRUE("
        'NUM_NON_STRICT_EQ(v1,"1"^^BIGINT))),xsd:integer))]\n   NATIVE [v0, v1]'
    )
    native = "SELECT * FROM (VALUES (7, 1), (8, 2), (9, NULL)) AS t (v0, v1)"
    query = projected(head, native).sql(dialect="trino")
    assert _on_duck(to_duckdb(query)) == [(8,), (9,), (None,)]
