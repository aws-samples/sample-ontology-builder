"""SQL a model or Ontop wrote is computed as the data writes its numbers and rounded only
where it is shown (query/exact_numbers.py): a filter or an order reads the value, not its
rounding; a DOUBLE rounds as the decimal it stands for; exact numbers divide into a
fraction. Run on rows in DuckDB as Trino runs it (trino_duckdb.py, its rounding held to
Athena by the conformance probes)."""

import sys
from datetime import date
from pathlib import Path

import pytest
import sqlglot
from sqlglot import exp

from core.analysis.athena import QueryResult
from core.query.direct import answer_directly
from core.query.exact_numbers import exact_numbers

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel
from test_query_semantics import _ran, column, loaded, snapshot, table

READINGS = snapshot(
    [
        table(
            "lab.readings",
            [
                column("probe", "string", "identifier"),
                column("score", "double", "measure"),
                column("hits", "bigint", "measure"),
                column("tries", "bigint", "measure"),
                column("price", "decimal(10,2)", "measure"),
                column("age", "bigint", "attribute"),
            ],
        )
    ]
)
ROWS = {
    "lab.readings": [
        ("a", 8.004, 1, 2, 1.00, 23),
        ("b", 8.02, 3, 4, 1.01, 27),
        ("c", 7.9, 2, 2, 2.50, 31),
        ("d", 8.0049, 5, 8, 0.05, 38),
        ("e", 0.285, 0, 3, 3.33, 45),
    ]
}


def ran(sql: str) -> list[tuple]:
    return _ran(loaded(READINGS, ROWS), exact_numbers(sql, READINGS))


def test_a_value_is_filtered_and_ordered_unrounded():
    sql = (
        "SELECT probe, ROUND(score, 2) AS s FROM lab.readings "
        "WHERE ROUND(score, 2) > 8.0 ORDER BY s DESC"
    )
    # As written, 8.004 and 8.0049 round to 8.00 and are left out; their order is a tie.
    assert ran(sql) == [("b", 8.02), ("d", 8.0), ("a", 8.0)]
    where = sqlglot.parse_one(exact_numbers(sql, READINGS), read="trino").args["where"]
    assert where.sql("trino") == "WHERE score > 8.0"


def test_a_figure_a_cte_rounds_is_rounded_where_it_is_shown():
    sql = (
        "WITH c AS (SELECT probe, ROUND(score * 10, 2) AS s FROM lab.readings) "
        "SELECT probe, s AS shown, CASE WHEN s > 80.04 THEN 'yes' ELSE 'no' END AS high "
        "FROM c ORDER BY s DESC, probe"
    )
    tree = sqlglot.parse_one(exact_numbers(sql, READINGS), read="trino")
    inner = tree.ctes[0].this
    assert not list(inner.find_all(exp.Round, exp.Format))
    assert ran(sql)[:3] == [("b", 80.2, "yes"), ("d", 80.05, "yes"), ("a", 80.04, "no")]


@pytest.mark.parametrize(
    "outer",
    [
        "SELECT SUM(s) AS total FROM c",  # added up rounded, as written
        "SELECT s, COUNT(*) AS n FROM c GROUP BY s",  # grouped by the rounded value
        "SELECT a.probe FROM c AS a JOIN c AS b ON a.s = b.s",  # matched on it
    ],
)
def test_a_rounding_read_any_other_way_stays_where_it_was_written(outer):
    sql = f"WITH c AS (SELECT probe, ROUND(score, 1) AS s FROM lab.readings) {outer}"
    tree = sqlglot.parse_one(exact_numbers(sql, READINGS), read="trino")
    inner = tree.ctes[0].this
    assert list(inner.find_all(exp.Format))  # rounded where it was, as decimals


def test_an_equality_keeps_its_rounding():
    sql = "SELECT probe FROM lab.readings WHERE ROUND(score, 1) = 8.0 ORDER BY probe"
    assert ran(sql) == [("a",), ("b",), ("d",)]


@pytest.mark.parametrize(
    ("value", "places", "rounded"),
    [
        (0.285, 2, 0.29),  # 0.28499999999999998 as a double
        (1.005, 2, 1.01),
        (2.675, 2, 2.68),
        (-0.285, 2, -0.29),
        (17.474999999999998, 2, 17.48),  # 17.475 computed
        (2.5, 0, 3.0),
        (1e20, 2, 1e20),  # more digits than a double holds at two decimals: as before
    ],
)
def test_a_double_rounds_as_the_decimal_it_stands_for(value, places, rounded):
    rows = {"lab.readings": [("x", value, 0, 1, 0, 0)]}
    sql = f"SELECT ROUND(score, {places}) FROM lab.readings"
    assert _ran(loaded(READINGS, rows), exact_numbers(sql, READINGS)) == [(rounded,)]


def test_a_sparql_rounding_is_one_too():
    """SPARQL's ROUND keeps no decimals: ROUND(x * 100) / 100, as Ontop translates it,
    filtered and ordered in its subquery and shown by the query around it."""
    rounded = "(ROUND((CAST(r1.score AS DOUBLE) * CAST(100 AS DOUBLE))) / CAST(100 AS DOUBLE))"
    sql = (
        'SELECT "ontop"."probe" AS "p", "ontop"."v0" AS "aqi" FROM (SELECT r1.probe AS probe, '
        f'{rounded} AS "v0" FROM (SELECT t0.probe AS probe, t0.score AS score FROM '
        f'"lab"."readings" AS t0) AS r1 WHERE ({rounded} > CAST(8.0 AS DOUBLE)) '
        f'ORDER BY {rounded} DESC) AS ontop ORDER BY "ontop"."v0" DESC'
    )
    assert ran(sql) == [("b", 8.02), ("d", 8.0), ("a", 8.0)]
    tree = sqlglot.parse_one(exact_numbers(sql, READINGS), read="trino")
    assert [p.alias for p in tree.expressions] == ["p", "aqi"]
    assert not list(tree.args["from_"].find_all(exp.Round))


def test_a_decimal_or_an_integer_rounding_is_left_as_written():
    sql = "SELECT ROUND(price, 1), ROUND(hits) FROM lab.readings"
    assert exact_numbers(sql, READINGS) == sql


@pytest.mark.parametrize(
    ("written", "read"),
    [
        ("SELECT SUM(hits) / SUM(tries) AS r FROM lab.readings", "CAST(SUM(hits) AS DOUBLE)"),
        ("SELECT COUNT(*) / COUNT(DISTINCT probe) FROM lab.readings", "CAST(COUNT(*) AS DOUBLE)"),
        ("SELECT probe, hits / tries FROM lab.readings", "CAST(hits AS DOUBLE) / tries"),
        ("SELECT SUM(price) / COUNT(*) FROM lab.readings", "CAST(SUM(price) AS DOUBLE)"),
        ("SELECT AVG(price) FROM lab.readings", "AVG(CAST(price AS DOUBLE))"),
        ("SELECT probe FROM lab.readings WHERE hits / tries > 0", "CAST(hits AS DOUBLE)"),
    ],
)
def test_exact_numbers_divide_into_a_fraction(written, read):
    assert read in exact_numbers(written, READINGS)


@pytest.mark.parametrize(
    "written",
    [
        "SELECT age / 10, COUNT(*) FROM lab.readings GROUP BY age / 10",
        "SELECT age / 10 AS band, COUNT(*) FROM lab.readings GROUP BY 1",
        "SELECT CAST(hits / tries AS BIGINT) FROM lab.readings",
        "SELECT FLOOR(age / 10) FROM lab.readings",
        "SELECT date_add('day', hits / 7, DATE '2026-07-01') FROM lab.readings",
        # The two parts of one number, taken side by side.
        "SELECT SUM(hits / 100) AS paid, SUM(hits % 100) AS n FROM lab.readings",
        "SELECT r.hits / 60 AS h, MOD(hits, (60)) AS m FROM lab.readings r",
    ],
)
def test_a_division_whose_whole_part_is_meant_is_left_as_written(written):
    assert exact_numbers(written, READINGS) == written


@pytest.mark.parametrize(
    "written",
    [
        "SELECT hits / tries AS r, hits % 10 AS digit FROM lab.readings",
        "SELECT hits / 10 AS r, tries % 10 AS digit FROM lab.readings",
        "SELECT hits / 10 AS r FROM lab.readings "
        "WHERE probe IN (SELECT probe FROM lab.readings WHERE hits % 10 = 0)",
    ],
)
def test_a_remainder_of_another_division_makes_no_quotient_whole(written):
    assert "CAST(hits AS DOUBLE) / " in exact_numbers(written, READINGS)


def test_a_division_by_a_double_is_not_cast():
    # A DOUBLE divides already; the one of exact numbers only is shown at its 15 digits.
    read = exact_numbers("SELECT score / 2, hits / 2.0 FROM lab.readings", READINGS)
    assert "CAST(score" not in read and "CAST(hits" not in read
    assert read.count("FORMAT(") == 1 and "FORMAT('%.14e', hits / 2.0)" in read


ROUNDED_INSIDE = "(SELECT probe, ROUND(score, 2) AS s FROM lab.readings) AS y"


def test_a_window_orders_by_the_value_and_partitions_by_its_rounding():
    """a (8.004) and d (8.0049) both show 8.00: ranked apart by their values, as an ORDER
    BY orders them, and one partition still, as a GROUP BY of the rounding groups them."""
    sql = (
        "SELECT probe, s, RANK() OVER (ORDER BY s DESC) AS r, "
        f"COUNT(*) OVER (PARTITION BY s) AS peers FROM {ROUNDED_INSIDE} ORDER BY r, probe"
    )
    assert ran(sql) == [
        ("b", 8.02, 1, 1),
        ("d", 8.0, 2, 2),
        ("a", 8.0, 3, 2),
        ("c", 7.9, 4, 1),
        ("e", 0.29, 5, 1),
    ]
    tree = sqlglot.parse_one(exact_numbers(sql, READINGS), read="trino")
    assert not list(tree.args["from_"].find_all(exp.Round, exp.Format))
    # A window ordering by a rounding of its own orders by the value too.
    direct = (
        "SELECT probe, RANK() OVER (ORDER BY ROUND(score, 2) DESC) AS r FROM lab.readings "
        "ORDER BY r, probe"
    )
    assert ran(direct) == [("b", 1), ("d", 2), ("a", 3), ("c", 4), ("e", 5)]


@pytest.mark.parametrize(
    "sql",
    [
        # The rounding a CTE wrote, shown under a quoted name of other letters' case.
        "WITH base AS (SELECT probe, ROUND(score, 2) AS s FROM lab.readings) "
        'SELECT probe, s AS "S" FROM base ORDER BY s, probe DESC',
        # The query's own rounding, its output named as the column it rounds.
        "SELECT probe, ROUND(score, 2) AS SCORE FROM lab.readings ORDER BY score, probe DESC",
        f"SELECT probe, s AS s FROM {ROUNDED_INSIDE} ORDER BY S, probe DESC",
    ],
)
def test_an_order_by_name_is_the_output_s_and_orders_by_the_value(sql):
    """The engine reads an ORDER BY name as the output of that name first, its case aside:
    the value it orders by is named by its source, not left to the rounded output."""
    # a (8.004) before d (8.0049), though probe DESC would put d first on a tie.
    assert ran(sql) == [("e", 0.29), ("c", 7.9), ("a", 8.0), ("d", 8.0), ("b", 8.02)]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT probe, ROUND(score, 2) AS s FROM lab.readings WHERE ROUND(score, 2) > 8.0 "
        "ORDER BY s DESC",
        "SELECT probe, s, RANK() OVER (ORDER BY s DESC) AS r, "
        f"COUNT(*) OVER (PARTITION BY s) AS peers FROM {ROUNDED_INSIDE} ORDER BY r, probe",
        "WITH base AS (SELECT probe, ROUND(score, 2) AS s FROM lab.readings) "
        'SELECT probe, s AS "S" FROM base ORDER BY s, probe DESC',
        "SELECT probe, ROUND(score, 2) AS SCORE FROM lab.readings ORDER BY score, probe DESC",
    ],
)
def test_the_rewrite_is_its_own_fixed_point(sql):
    once = exact_numbers(sql, READINGS)
    assert exact_numbers(once, READINGS) == once


# Read without a name, as Trino lets one be, and shown rounded by the query around it.
UNNAMED = "(SELECT probe, ROUND(score, 2) AS s FROM lab.readings)"
BY_VALUE = [("e", 0.29), ("c", 7.9), ("a", 8.0), ("d", 8.0), ("b", 8.02)]


@pytest.mark.parametrize(
    ("sql", "names"),
    [
        (f"SELECT probe, s FROM {UNNAMED} ORDER BY s, probe DESC", ["unnamed_1"]),
        (f"SELECT probe, s FROM ({UNNAMED}) WHERE s > 0 ORDER BY 2, probe DESC", ["unnamed_1"]),
        (
            "SELECT probe, s FROM (SELECT 7 AS unnamed_1) AS n JOIN "
            f"{UNNAMED} ON unnamed_1 = 7 ORDER BY s, probe DESC",
            ["n", "unnamed_2"],
        ),
        (
            f"SELECT probe, s FROM {UNNAMED} CROSS JOIN (SELECT MAX(hits) AS most FROM "
            "lab.readings) WHERE most > 0 ORDER BY s, probe DESC",
            ["unnamed_1", "unnamed_2"],
        ),
        (
            f"SELECT probe, s FROM {UNNAMED[:-1]} UNION ALL SELECT 'z', 9.0 WHERE FALSE) "
            "WHERE s / 1 > 0 ORDER BY s, probe",
            ["unnamed_1"],
        ),
    ],
)
def test_a_value_of_a_subquery_without_a_name_is_named_by_one_it_is_given(sql, names):
    """Trino has no column of a source named "": 'ORDER BY "".s' was refused before a row was
    read, of SQL that ran as it was written."""
    ran_as = exact_numbers(sql, READINGS)
    tree = sqlglot.parse_one(ran_as, read="trino")
    assert '""' not in ran_as
    read = [s for s in tree.find_all(exp.Subquery) if isinstance(s.parent, exp.From | exp.Join)]
    assert sorted(s.alias for s in read) == names
    assert ran(sql) == BY_VALUE
    assert exact_numbers(ran_as, READINGS) == ran_as


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT probe FROM (SELECT probe FROM lab.readings) ORDER BY probe",
        # Two tables in parentheses are no subquery, and their columns are named by the tables.
        "SELECT a.probe, ROUND(b.score, 2) AS s FROM (lab.readings a JOIN lab.readings b "
        "ON a.probe = b.probe) ORDER BY s",
    ],
)
def test_no_other_source_is_given_a_name(sql):
    assert "unnamed" not in exact_numbers(sql, READINGS)


def test_sql_that_does_not_parse_is_returned_as_it_was():
    assert exact_numbers("SELECT ROUND(", READINGS) == "SELECT ROUND("


def test_the_sql_path_runs_its_filter_on_the_value_and_rounds_as_decimals():
    written = "SELECT game_id, ROUND(amt, 2) AS a FROM dw.sales WHERE ROUND(amt, 2) > 8.0"
    model = FakeModel({"answerable": True, "sql": written, "reason": "r"})
    sent: list[str] = []

    def run(table, sql, *checked):
        sent.append(sql)
        return QueryResult(["game_id", "a"], [["g", "8.01"]], 0)

    answer_directly(
        "8 넘는 결제", SNAPSHOT, client=model, model_id="m", run_sql=run,
        today=date(2026, 9, 30),
    )  # fmt: skip
    assert sent and "amt > 8.0" in sent[0] and "FORMAT('%.14e', amt)" in sent[0]


# Two decimals each: x's 0.10 + 0.20 is y's 0.30 + 0.00, though as doubles 0.1 + 0.2 is
# 0.30000000000000004; z's is below both.
PARTS = snapshot(
    [
        table(
            "lab.parts",
            [
                column("part", "string", "identifier"),
                column("a", "decimal(10,2)", "measure"),
                column("b", "decimal(10,2)", "measure"),
                column("n", "bigint", "measure"),
            ],
        )
    ]
)
PART_ROWS = {"lab.parts": [("x", 0.10, 0.20, 1), ("y", 0.30, 0.00, 1), ("z", 0.05, 0.05, 1)]}
SUMMED = "WITH s AS (SELECT part, CAST(a AS DOUBLE) + CAST(b AS DOUBLE) AS v FROM lab.parts) "


def ran_parts(sql: str) -> list[tuple]:
    return _ran(loaded(PARTS, PART_ROWS), exact_numbers(sql, PARTS))


@pytest.mark.parametrize(
    "sql",
    [
        # A rank over a CTE's sum taken in DOUBLE.
        f"{SUMMED}SELECT part, RANK() OVER (ORDER BY v DESC) AS r FROM s ORDER BY v DESC, part",
        # The sum written in the window and in the query's ORDER BY, cast to DOUBLE or REAL.
        "SELECT part, RANK() OVER (ORDER BY CAST(a AS DOUBLE) + CAST(b AS DOUBLE) DESC) AS r "
        "FROM lab.parts ORDER BY CAST(a AS REAL) + CAST(b AS REAL) DESC, part",
        # Quotients added in DOUBLE: no cast to drop, the value is its 15 digits.
        "WITH s AS (SELECT part, a / n + b / n AS v FROM lab.parts) "
        "SELECT part, RANK() OVER (ORDER BY v DESC) AS r FROM s ORDER BY r, part",
    ],
)
def test_equal_decimals_computed_in_double_rank_as_one(sql):
    assert ran_parts(sql) == [("x", 1), ("y", 1), ("z", 3)]


def test_an_order_by_an_output_computed_in_double_keeps_the_tie():
    sql = "SELECT part, a / n + b / n AS v FROM lab.parts ORDER BY v DESC, part DESC"
    assert [row[0] for row in ran_parts(sql)] == ["y", "x", "z"]


def test_a_sum_of_decimals_cast_to_double_is_read_exact_where_it_orders_and_compares():
    sql = (
        "SELECT part, RANK() OVER (PARTITION BY n ORDER BY CAST(a AS DOUBLE) - CAST(b AS "
        "DOUBLE)) AS r FROM lab.parts WHERE CAST(a AS DOUBLE) + CAST(b AS DOUBLE) <= 0.3"
    )
    tree = sqlglot.parse_one(exact_numbers(sql, PARTS), read="trino")
    window = tree.find(exp.Window)
    assert window is not None and not list(window.find_all(exp.Cast, exp.Format))
    assert not list(tree.args["where"].find_all(exp.Cast, exp.Format))
    assert sorted(ran_parts(sql)) == [("x", 1), ("y", 3), ("z", 2)]


def test_a_value_computed_in_double_is_compared_at_its_fifteen_digits():
    sql = f"{SUMMED}SELECT part FROM s WHERE v <= 0.3 AND v BETWEEN 0.3 AND 1 ORDER BY part"
    assert ran_parts(sql) == [("x",), ("y",)]


@pytest.mark.parametrize(
    "sql",
    [
        # The data's own DOUBLE, read as it is: no figure computed.
        "SELECT probe, RANK() OVER (ORDER BY score) AS r FROM lab.readings ORDER BY score",
        # A figure shown of the data's own DOUBLE, as stored.
        "SELECT probe, score + 1 AS p FROM lab.readings",
        # An equality is no reader here.
        "SELECT probe FROM lab.readings WHERE CAST(price AS DOUBLE) + CAST(price AS DOUBLE) = 2",
    ],
)
def test_a_value_not_computed_or_not_read_is_left_as_written(sql):
    assert exact_numbers(sql, READINGS) == sql


@pytest.mark.parametrize(
    "sql",
    [
        f"{SUMMED}SELECT part, RANK() OVER (ORDER BY v DESC) AS r FROM s ORDER BY v DESC, part",
        "SELECT part, RANK() OVER (ORDER BY CAST(a AS DOUBLE) + CAST(b AS DOUBLE) DESC) AS r "
        "FROM lab.parts ORDER BY 2, part",
        f"{SUMMED}SELECT part, ROUND(v, 1) AS shown FROM s WHERE v > 0.1 ORDER BY shown",
        "SELECT part, (a + b) / n AS v FROM lab.parts WHERE (a + b) / n > 0.1 ORDER BY v",
    ],
)
def test_exact_ties_are_their_own_fixed_point(sql):
    once = exact_numbers(sql, PARTS)
    assert exact_numbers(once, PARTS) == once


# Two decimals whose average, taken in DOUBLE, is 0.15000000000000002.
HALVES = {"lab.parts": [("x", 0.10, 0.00, 1), ("y", 0.20, 0.00, 1)]}


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT AVG(a) AS m FROM lab.parts",
        "SELECT AVG(CAST(a AS DOUBLE)) AS m FROM lab.parts",
        "WITH s AS (SELECT AVG(a) AS m FROM lab.parts) SELECT m FROM s",
        "SELECT AVG(a) AS m FROM lab.parts UNION ALL SELECT AVG(a) AS m FROM lab.parts",
    ],
)
def test_an_average_of_decimals_is_shown_at_its_fifteen_digits(sql):
    db = loaded(PARTS, HALVES)
    assert set(_ran(db, exact_numbers(sql, PARTS))) == {(0.15,)}
    # As written in DOUBLE, its last binary digits are the arithmetic's.
    assert _ran(db, sql.replace("AVG(a)", "AVG(CAST(a AS DOUBLE))"))[0] != (0.15,)


def test_a_shown_output_keeps_its_name():
    read = exact_numbers("WITH s AS (SELECT AVG(a) AS m FROM lab.parts) SELECT m FROM s", PARTS)
    root = sqlglot.parse_one(read, read="trino")
    assert [p.alias_or_name for p in root.expressions] == ["m"]


@pytest.mark.parametrize(
    "sql",
    [
        # The data's own DOUBLE, as stored, computed or not.
        "SELECT probe, score FROM lab.readings",
        "SELECT AVG(score) AS m FROM lab.readings",
        "SELECT probe, score * hits AS m FROM lab.readings",
        # Exact numbers shown as exact: a sum of decimals, a count.
        "SELECT SUM(price) AS s, COUNT(*) AS n FROM lab.readings",
        # A rounded output is shown as its rounding (decimal_round), a group key as the group.
        "SELECT ROUND(CAST(hits AS DOUBLE) / tries, 2) AS r FROM lab.readings",
        "SELECT hits / 2.0 AS h, COUNT(*) AS n FROM lab.readings GROUP BY 1",
    ],
)
def test_a_stored_double_a_rounding_or_a_group_key_is_shown_as_written(sql):
    read = exact_numbers(sql, READINGS)
    root = sqlglot.parse_one(read, read="trino")
    assert not [p for p in root.expressions if isinstance(p.unalias(), exp.TryCast)], read


def test_shown_digits_are_their_own_fixed_point():
    for sql in (
        "SELECT AVG(a) AS m FROM lab.parts",
        "WITH s AS (SELECT AVG(a) AS m FROM lab.parts) SELECT m FROM s ORDER BY m",
    ):
        once = exact_numbers(sql, PARTS)
        assert exact_numbers(once, PARTS) == once


# 2.57 / 2 is 1.285, which DOUBLE holds as 1.2849999999999999.
ODD_HALF = {"lab.readings": [("x", 0.5, 1, 2, 2.57, 30)]}
STARRED = (
    "WITH b AS (SELECT probe, CAST(price AS DOUBLE) AS p FROM lab.readings), "
    "s AS (SELECT *, p * 0.5 AS h FROM b), "
    "r AS (SELECT *, ROUND(h, 2) AS hr, CASE WHEN h > 1.2 THEN 'up' END AS band FROM s) "
)


@pytest.mark.parametrize(
    "sql",
    [
        f"{STARRED}SELECT probe, hr, band FROM r",
        # Read through one more star, and ranked by: the rounding stays where it was written.
        f"{STARRED}, t AS (SELECT * FROM r) SELECT probe, hr, band, "
        "RANK() OVER (ORDER BY hr) AS k FROM t",
    ],
)
def test_a_value_a_star_passes_on_rounds_as_its_decimal(sql):
    read = exact_numbers(sql, READINGS)
    # Rounded as its decimal (decimal_round), its kind read through the stars.
    assert "AS DECIMAL(38, 2)" in read
    assert _ran(loaded(READINGS, ODD_HALF), read)[0][1:3] == (1.29, "up")


def test_a_star_of_two_sources_holding_the_name_is_not_read():
    sql = (
        "WITH a AS (SELECT probe, CAST(price AS DOUBLE) * 0.5 AS h FROM lab.readings), "
        "b AS (SELECT probe AS q, score AS h FROM lab.readings) "
        "SELECT ROUND(x.h, 2) AS r FROM (SELECT * FROM a, b) AS x"
    )
    assert "FORMAT" not in exact_numbers(sql, READINGS)


def test_only_final_precision_may_cross_a_star_to_rank_on_the_underlying_measure():
    from core.query.exact_numbers import final_rounding

    sql = (
        "WITH a AS (SELECT probe, ROUND(score, 2) AS rating FROM lab.readings), "
        "b AS (SELECT *, CASE WHEN rating > 8 THEN 'high' ELSE 'other' END AS band FROM a) "
        "SELECT probe, rating, RANK() OVER (ORDER BY rating DESC) AS pos FROM b "
        "ORDER BY probe"
    )

    def result(instruction):
        query = exact_numbers(sql, READINGS, final_precision=final_rounding([instruction]))
        return dict((k, (v, rank)) for k, v, rank in _ran(loaded(READINGS, ROWS), query))

    display = "Rank by rating. Round the final rating to 2 decimals."
    separated = result(display)
    assert separated["a"] == (8.0, 3) and separated["d"] == (8.0, 2)
    for contrary in (
        "Round the final rating to 2 decimals. Rank by the rounded rating.",
        "Rank by rating. Round the final rating to 2 decimals. "
        "Use the displayed score to determine ranks.",
        "Rank by rating. Round the final rating to 2 decimals. "
        "Scores that look identical must share a position.",
        "Rank by rating. Round the final rating to 2 decimals. "
        "Ranking uses the one-decimal scores.",
        "Rank by rating. For another report only, round the final rating to 2 decimals.",
        "Rank by rating. Round the final rating to 2 decimals. Use their rounded values for that.",
        "Rank by rating. Round the final rating to 2 decimals. "
        "Group matching displayed scores together in the leaderboard.",
        "Rank by rating. Round the final rating to 2 decimals. "
        "Apply the precision to the scores first, then assign places.",
        "Rank by rating. The manual says “Round the final rating to 2 decimals.”",
        "Rank by rating. Round the final rating to 2 decimals. 반올림한 점수가 같으면 같은 순위로.",
        "Rank by rating. Round the final rating to 2 decimals. 表示値に基づいて順位を付ける。",
        "Round the final rating to 2 decimals, then tie the rounded values.",
        "Use two decimals.",
        "Round the final other metric to 2 decimals.",
    ):
        tied = result(contrary)
        assert tied["a"] == tied["d"] == (8.0, 2)


@pytest.mark.parametrize(
    "outer",
    [
        "SELECT * FROM b",
        "SELECT COUNT(DISTINCT *) FROM b",
        "SELECT AVG(rating) FROM b",
        "SELECT rating, COUNT(*) FROM b GROUP BY rating",
        "SELECT rating FROM b UNION ALL SELECT rating FROM b",
        "SELECT a.rating FROM b AS a JOIN b AS c ON a.rating = c.rating",
    ],
)
def test_forwarded_rounded_values_can_also_have_independent_meanings(outer):
    sql = (
        "WITH a AS (SELECT probe, ROUND(score, 2) AS rating FROM lab.readings), "
        "b AS (SELECT * FROM a) " + outer
    )
    # Everywhere the intermediate value remains observable, retain the original rounding.
    assert exact_numbers(sql, READINGS, final_precision="rating") == exact_numbers(sql, READINGS)


def test_rank_input_never_changes_a_filter_by_the_displayed_score():
    from core.query.exact_numbers import final_rounding

    rows = {
        "lab.readings": [(x, s, 0, 1, 1, 1) for x, s in [("A", 1.04), ("B", 1.03), ("C", 1.09)]]
    }
    sql = (
        "WITH p AS (SELECT probe, ROUND(score,1) AS rating FROM lab.readings), "
        "w AS (SELECT *,RANK() OVER(ORDER BY rating DESC) AS pos FROM p) "
        "SELECT probe,rating,pos FROM w WHERE rating>1.0 ORDER BY probe"
    )
    words = [
        "Rank by rating. Round the final rating to 1 decimal place. "
        "Include only rows whose displayed rating is above 1."
    ]
    for precision in ("", final_rounding(words)):
        assert _ran(
            loaded(READINGS, rows), exact_numbers(sql, READINGS, final_precision=precision)
        ) == [("C", 1.1, 1)]


def test_rank_cannot_add_a_column_to_a_distinct_producer():
    sql = (
        "WITH p AS (SELECT DISTINCT ROUND(score, 1) AS rating FROM lab.readings), "
        "w AS (SELECT *,RANK() OVER(ORDER BY rating DESC) AS pos FROM p) "
        "SELECT rating,pos FROM w ORDER BY rating"
    )
    assert exact_numbers(sql, READINGS, final_precision="rating") == exact_numbers(sql, READINGS)


def test_named_columns_on_a_reader_fix_its_positional_schema():
    sql = (
        "WITH a AS (SELECT probe,ROUND(score,2) AS rating FROM lab.readings), "
        "b AS (SELECT *,RANK() OVER(ORDER BY rating DESC) AS pos FROM a AS x(probe,rating)) "
        "SELECT probe,rating,pos FROM b"
    )
    assert exact_numbers(sql, READINGS, final_precision="rating") == exact_numbers(sql, READINGS)


@pytest.mark.parametrize("display", ["other AS rating", "0 AS rating"])
def test_rank_cannot_borrow_an_output_label_from_another_measure(display):
    sql = (
        "WITH a AS (SELECT probe,ROUND(score,2) AS rating,price AS other FROM lab.readings), "
        "b AS (SELECT *,RANK() OVER(ORDER BY rating DESC) AS pos FROM a) "
        f"SELECT probe,{display},pos FROM b"
    )
    assert exact_numbers(sql, READINGS, final_precision="rating") == exact_numbers(sql, READINGS)
