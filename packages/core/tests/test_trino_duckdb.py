"""The tests' executor (trino_duckdb.py) translates each construct one way, whatever
surrounds it: a rewrite of a node keeps the rewrites of the nodes under it."""

import math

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
        "CAST(CASE WHEN x > 5 THEN '1' ELSE '0' END AS BIGINT)",
        # Its type is the column's, which is not known here.
        "CASE WHEN x > 5 THEN '0' ELSE g END",
    ],
)
def test_values_of_one_type_run(written):
    grouped = " GROUP BY g" if "SUM(" in written else ""
    duckdb.connect().execute(to_duckdb(f"SELECT {written} AS v FROM {ROWS}{grouped}")).fetchall()


@pytest.mark.parametrize(
    ("made", "read"),
    [
        ("SUM(x)", "COALESCE(r.v, '0')"),
        ("COUNT(*)", "CASE WHEN r.g = 'a' THEN r.v ELSE '0' END"),
        ("CAST(MAX(x) AS DOUBLE)", "COALESCE(COALESCE(r.v, NULL), 'none')"),
    ],
)
def test_a_figure_an_inner_query_makes_is_no_text_beside_one(made, read):
    """What a zero for no rows was written as, over the sum itself (2026-12-31: DuckDB answered
    it, and the warehouse never did)."""
    inner = f"(SELECT g, {made} AS v FROM {ROWS} GROUP BY g) AS r"
    with pytest.raises(TypeMismatch, match="TYPE_MISMATCH"):
        to_duckdb(f"SELECT {read} AS v FROM {inner}")
    texts = f"SELECT COALESCE(r.v, 'none') AS v FROM (SELECT MAX(g) AS v FROM {ROWS}) AS r"
    assert duckdb.connect().execute(to_duckdb(texts)).fetchall() == [("b",)]


def test_a_text_cast_to_a_whole_number_is_the_number_it_writes():
    """The cast of a computed figure is rounded, as Trino rounds it; a text has nothing to
    round, and DuckDB has no ROUND of one."""
    said = "CAST(CASE WHEN x > 5 THEN '1' ELSE '0' END AS BIGINT)"
    halved = "CAST(CASE WHEN x > 5 THEN x / 2.0 ELSE 0.0 END AS BIGINT)"
    sql = to_duckdb(f"SELECT SUM({said}), SUM({halved}) FROM {ROWS}")
    # 9 and 8 are over 5: 4.5 is 5, 4.0 is 4.
    assert duckdb.connect().execute(sql).fetchall() == [(2, 9)]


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


# (the text, the pattern, the text put in, what Trino 478 gives)
PUT_IN = [
    ("a1b2", "([a-z])([0-9])", "$2$1", "1a2b"),
    ("a1b2", "[0-9]", "<$0>", "a<1>b<2>"),
    ("a1b", "([0-9])", "<$1>0", "a<1>0b"),
    # As many digits as name a group: one group here, twelve below.
    ("a1b", "([0-9])", "$10", "a10b"),
    ("a1b", "([0-9])", "$01", "a1b"),
    ("abcdefghijkl", "(a)(b)(c)(d)(e)(f)(g)(h)(i)(j)(k)(l)", "$13", "a3"),
    ("a1b", "(?<d>[0-9])", "<${d}>", "a<1>b"),
    ("a1b", "(a)(?<d>[0-9])", "${d}$1", "1ab"),
    ("a1b", "(a)(?<d>[0-9])", "$1-$2", "a-1b"),
    # A backslash keeps what follows it as it is.
    ("a1b", "[0-9]", r"\$", "a$b"),
    ("a1b", "[0-9]", r"\$1", "a$1b"),
    ("a1b", "[0-9]", r"\\", r"a\b"),
    ("a1b", "([0-9])", r"\\$1", r"a\1b"),
    ("a1b", "([0-9])", r"\1", "a1b"),
    # What is no group of its own, and so not counted before one that is named: an escaped (,
    # one in a list of characters (whose first may be a ]), and (?:.
    ("(1)", r"\((?<d>[0-9])\)", "${d}", "1"),
    ("(b", "[(](?<d>b)", "${d}", "b"),
    ("](b", "[](](?<d>[(b])", "${d}", "(b"),
    ("a(b", "[^](](?<d>[(])", "${d}", "(b"),
    ("a[b", r"[\](]?a(?<d>.)", "${d}", "[b"),
    ("ab", "(?:a)(?<d>b)", "${d}", "b"),
    ("a1b", r"\(?([0-9])\)?", "$1$1", "a11b"),
    ("a1b", "[(]?([0-9])", "$1#", "a1#b"),
    ("a]b", "[]](b)", "$1", "ab"),
    ("a1b", "(?:[0-9])", "$0$0", "a11b"),
    ("a1b", "(?i)(A)(?:1)", "$1", "ab"),
    ("a1b", "(x)?1", "[$1]", "a[]b"),
    ("a1b", "([0-9])", "", "ab"),
    ("aaa", "x*", "-", "-a-a-a-"),
    # A text that names no group is not read where nothing matches.
    ("xyz", "[0-9]", "$1", "xyz"),
]


def _replaced(text, pattern, put):
    said = to_duckdb(f"SELECT REGEXP_REPLACE('{text}', '{pattern}', '{put}')")
    [(got,)] = duckdb.connect().execute(said).fetchall()
    return got


@pytest.mark.parametrize(("text", "pattern", "put", "given"), PUT_IN)
def test_the_text_put_in_for_a_match_names_its_groups_as_trino_reads_them(
    text, pattern, put, given
):
    assert _replaced(text, pattern, put) == given


@pytest.mark.parametrize("put", ["$2", "$", "$x", "\\", "${e}", "${d"])
def test_a_text_put_in_that_names_no_group_fails_as_trino_fails_it(put):
    with pytest.raises(duckdb.Error, match="Illegal replacement sequence"):
        _replaced("a1b", "(?<d>[0-9])", put)


def test_a_group_duckdb_has_no_name_for_is_said_and_not_read_as_another():
    with pytest.raises(NotImplementedError, match="past the ninth"):
        to_duckdb("SELECT REGEXP_REPLACE(x, '(a)(b)(c)(d)(e)(f)(g)(h)(i)(j)(k)(l)', '$12$1')")


def test_a_pattern_or_a_text_put_in_that_is_no_text_of_the_query_is_left_to_the_engine():
    assert "p, '$1'" in to_duckdb("SELECT REGEXP_REPLACE(x, p, '$1') FROM t")
    assert "|| '$1'" in to_duckdb("SELECT REGEXP_REPLACE(x, '(a)', y || '$1') FROM t")


INF, NAN = math.inf, math.nan
# (a function of x and y, x, y, what Trino 478 gives)
FUNCTIONS = [
    ("LN(x)", 0, None, -INF),
    ("LN(x)", -1, None, NAN),
    ("LN(x)", 1, None, 0),
    ("LN(x)", INF, None, INF),
    ("LN(x)", None, None, None),
    ("LOG10(x)", 0, None, -INF),
    ("LOG10(x)", -1, None, NAN),
    ("LOG10(x)", 1000, None, 3),
    ("LOG2(x)", 0, None, -INF),
    ("LOG2(x)", -8, None, NAN),
    ("LOG(3, x)", 0, None, -INF),
    ("LOG(3, x)", 1, None, 0),
    ("EXP(x)", 1000, None, INF),
    ("EXP(x)", -1000, None, 0),
    ("POWER(x, y)", -8, 1 / 3, NAN),
    ("POWER(x, y)", 0, -1, INF),
    ("POWER(x, y)", -0.0, -1, -INF),
    ("POWER(x, y)", 10, 400, INF),
    ("POWER(x, y)", -10, 401, -INF),
    ("POWER(x, y)", NAN, 0, 1),
    ("POWER(x, y)", 1, NAN, NAN),
    ("POWER(x, y)", 1, INF, NAN),
    ("POWER(x, y)", -1, -INF, NAN),
    ("POWER(x, y)", -8, 3, -512),
    ("POWER(x, 2)", -8, None, 64),
    ("IS_FINITE(x)", 2, None, True),
    ("IS_FINITE(x)", INF, None, False),
    ("IS_FINITE(x)", NAN, None, False),
]


@pytest.mark.parametrize(("written", "x", "y", "given"), FUNCTIONS)
def test_a_function_of_a_number_it_has_none_of_gives_what_trino_gives(written, x, y, given):
    db = duckdb.connect()
    db.execute("CREATE TABLE t (x DOUBLE, y DOUBLE)")
    db.execute("INSERT INTO t VALUES (?, ?)", [x, y])
    [(got,)] = db.execute(to_duckdb(f"SELECT {written} FROM t")).fetchall()
    assert got == given or (math.isnan(got) and math.isnan(given))


# (a text of JSON, a value written in SQL, what Trino 478 says of json_array_contains)
CONTAINS = [
    ('["a","b"]', "'a'", True),
    ('["a","b"]', "'A'", False),
    ('[ "a" ]', "'a'", True),
    (r'["\u0061"]', "'a'", True),
    ('[["a"]]', "'a'", False),
    ('[{"a":"a"}]', "'a'", False),
    ("[]", "'a'", False),
    ("[null]", "'null'", False),
    # A text is no number, and a number written with a point is no whole one.
    ('["1"]', "1", False),
    ('["1"]', "'1'", True),
    ("[1, 2]", "'1'", False),
    ("[1, 2]", "BIGINT '2'", True),
    ("[1.0]", "1", False),
    ("[1.0]", "DOUBLE '1.0'", True),
    ("[1e0]", "DOUBLE '1.0'", True),
    ("[1, 2]", "DOUBLE '1.0'", False),
    ('["a", 1, 2.5, true, null]', "2.5", True),
    ('["a", 1, 2.5, true, null]', "true", True),
    ('["true"]', "true", False),
    # Of no value, and of what is no list, nothing is said.
    ('["a","b"]', "CAST(NULL AS VARCHAR)", None),
    ('{"a":1}', "'a'", None),
    ('"a"', "'a'", None),
    ("no json", "'a'", None),
    ("", "'a'", None),
    (None, "'a'", None),
]


@pytest.mark.parametrize(("text", "value", "given"), CONTAINS)
def test_a_value_is_looked_for_in_a_json_list_as_trino_looks_for_it(text, value, given):
    db = duckdb.connect()
    db.execute("CREATE TABLE t (x VARCHAR)")
    db.execute("INSERT INTO t VALUES (?)", [text])
    asked = f"JSON_ARRAY_CONTAINS(x, {value})"
    sql = f"SELECT {asked}, COUNT(*) FILTER (WHERE {asked}) FROM t GROUP BY 1"
    assert db.execute(to_duckdb(sql)).fetchall() == [(given, 1 if given else 0)]


def test_a_list_of_a_field_is_searched_as_the_field_s_text_is():
    db = duckdb.connect()
    db.execute("CREATE TABLE t (x VARCHAR)")
    db.execute("""INSERT INTO t VALUES ('{"on": ["a", "b"]}'), ('{"on": "a"}'), ('{}')""")
    for read in ("JSON_EXTRACT(x, '$.on')", "JSON_EXTRACT(JSON_PARSE(x), '$.on')"):
        sql = f"SELECT JSON_ARRAY_CONTAINS({read}, 'a') FROM t"
        assert [v for (v,) in db.execute(to_duckdb(sql)).fetchall()] == [True, None, None]
