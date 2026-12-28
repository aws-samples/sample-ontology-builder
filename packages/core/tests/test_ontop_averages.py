"""An average of nothing is 0 in SPARQL, and Ontop writes that 0: into its SQL, and into the
head the answer's columns are made by. An answer shows none, keeps no row by it and counts
it in no other average; beside whole numbers the average is not made one. The forms are
Ontop's own, as its container writes them."""

import duckdb
import pytest
from trino_duckdb import to_duckdb

from core.query.ontop_averages import without_filled_averages
from core.query.ontop_head import projected

READ = "?r <urn:x:score> ?v"
PLAIN = f"SELECT (AVG(?v) AS ?a) WHERE {{ {READ} }}"
BY_TEAM = (
    "SELECT ?t (AVG(?v) AS ?a) WHERE { ?r <urn:x:team> ?t OPTIONAL { ?r <urn:x:score> ?v } } "
    "GROUP BY ?t"
)
AVERAGE = 'CONSTRUCT [a] [a/RDF(DECIMAL(38, 18)ToVARCHAR(COALESCE2(avg1,"0"^^BIGINT)),'
TYPES = "IF_THEN_ELSE(IS_NOT_NULL(avg1),xsd:decimal,xsd:integer))]"
HEAD = f"ans1(a)\n{AVERAGE}{TYPES}\n   NATIVE [avg1]"
# Red scored 3, 4 and 4; blue has two rows and no score; grey 6.
ROWS = [("red", 3), ("red", 4), ("red", 4), ("blue", None), ("blue", None), ("grey", 6)]


def shown(sql, head=None, rows=ROWS):
    """The rows the SQL gives, or those the head makes of them."""
    con = duckdb.connect()
    con.execute("CREATE TABLE games (team VARCHAR, score BIGINT)")
    if rows:
        con.executemany("INSERT INTO games VALUES (?, ?)", rows)
    read = projected(head, sql).sql("trino") if head else sql
    return [
        tuple(float(v) if isinstance(v, int | float) or hasattr(v, "as_tuple") else v for v in row)
        for row in con.execute(to_duckdb(read)).fetchall()
    ]


def test_an_average_of_no_value_is_none_in_the_column_the_head_makes():
    native = 'SELECT AVG(r1."score") AS "avg1" FROM games r1 WHERE r1."score" IS NOT NULL'
    assert shown(native, HEAD, rows=[]) == [(0.0,)]  # as Ontop writes it
    sql, head = without_filled_averages(PLAIN, native, HEAD)
    assert sql == native  # its SQL fills none here: the head does
    assert shown(sql, head, rows=[]) == [(None,)]
    assert shown(sql, head) == shown(native, HEAD) == [(4.25,)]


def test_a_figure_made_of_an_average_of_no_value_is_none():
    """ROUND(AVG(?v) * 10) / 10, as Ontop writes the average it multiplies: once as a
    decimal, once as the whole number its 0 would be."""
    mean = 'AVG(r1."score")'
    native = (
        f"SELECT CASE WHEN {mean} IS NOT NULL THEN "
        f"CAST((COALESCE({mean},0) * CAST(10 AS DECIMAL(38, 18))) AS VARCHAR) ELSE "
        f'CAST((CAST(COALESCE({mean},0) AS BIGINT) * 10) AS VARCHAR) END AS "v0" '
        'FROM games r1 WHERE r1."score" IS NOT NULL'
    )
    sql, _ = without_filled_averages(PLAIN, native, None)
    assert shown(native, rows=[]) == [("0",)]
    assert shown(sql, rows=[]) == [(None,)]
    assert "COALESCE" not in sql
    assert "BIGINT" not in sql


def test_a_group_with_no_value_is_not_a_zero_in_the_average_of_the_groups():
    native = (
        'SELECT AVG(COALESCE(r3."avg1",0)) AS "avg0" FROM (SELECT AVG(r1."score") AS "avg1", '
        'r1."team" AS "team1" FROM games r1 GROUP BY r1."team") r3'
    )
    sql, _ = without_filled_averages(BY_TEAM, native, None)
    [(filled,)], [(measured,)] = shown(native), shown(sql)
    assert round(filled, 4) == round((11 / 3 + 0 + 6) / 3, 4)
    assert round(measured, 4) == round((11 / 3 + 6) / 2, 4)


@pytest.mark.parametrize("joined", [", ", " LEFT OUTER JOIN "])
def test_a_whole_number_is_compared_with_the_average_and_not_with_its_whole_part(joined):
    """The scores above the average of red, 3.67: 4 is, and is not above 4."""
    on = " ON 1 = 1" if "JOIN" in joined else ""
    native = (
        f'SELECT r1."score" AS "score1" FROM games r1{joined}(SELECT AVG(r2."score") AS "avg1" '
        f"FROM games r2 WHERE r2.\"team\" = 'red') r4{on} "
        'WHERE (r1."score" > CAST(COALESCE(r4."avg1",0) AS BIGINT) AND r1."score" IS NOT NULL)'
    )
    sql, _ = without_filled_averages(PLAIN, native, None)
    assert sorted(shown(native)) == [(6.0,)]
    assert sorted(shown(sql)) == [(4.0,), (4.0,), (6.0,)]
    assert 'r1."score" > r4."avg1"' in sql


def test_a_row_is_not_above_an_average_of_no_value():
    native = (
        'SELECT r1."score" AS "score1" FROM games r1, (SELECT AVG(r2."score") AS "avg1" FROM '
        'games r2 WHERE r2."team" = \'blue\') r4 WHERE r1."score" > COALESCE(r4."avg1",0)'
    )
    sql, _ = without_filled_averages(PLAIN, native, None)
    assert len(shown(native)) == 4  # every score is above the 0 blue never scored
    assert shown(sql) == []


@pytest.mark.parametrize(
    ("way", "filled", "measured"),
    [("NULLS FIRST", ["blue", "red"], ["red", "grey"]), ("DESC NULLS LAST", ["grey"], ["grey"])],
)
def test_a_group_of_no_average_is_ranked_last_whichever_way(way, filled, measured):
    native = (
        'SELECT r1."team" AS "team1", AVG(r1."score") AS "avg1" FROM games r1 GROUP BY '
        f'r1."team" ORDER BY COALESCE(AVG(r1."score"),0) {way} LIMIT {len(filled)}'
    )
    sql, _ = without_filled_averages(BY_TEAM, native, None)
    assert [team for team, _ in shown(native)] == filled
    assert [team for team, _ in shown(sql)] == measured


def test_a_key_made_of_an_average_is_ranked_last_too_and_the_keys_beside_it_are_left():
    native = (
        'SELECT r1."team" AS "team1" FROM games r1 GROUP BY r1."team" ORDER BY '
        '(COALESCE(AVG(r1."score"),0) * 2) NULLS FIRST, r1."team" NULLS FIRST'
    )
    sql, _ = without_filled_averages(BY_TEAM, native, None)
    assert [team for (team,) in shown(sql)] == ["red", "grey", "blue"]
    assert sql.endswith('ORDER BY (AVG(r1."score") * 2), r1."team" NULLS FIRST')


def test_the_zero_the_sparql_asks_for_stays():
    """COALESCE(AVG(?v), 0) comes back over the text of the term, around Ontop's own."""
    own = (
        'ans1(a)\nCONSTRUCT [a] [a/RDF(COALESCE2(DECIMAL(38, 18)ToVARCHAR(COALESCE2(avg1,"0"^^'
        'BIGINT)),"0"^^VARCHAR),COALESCE2(IF_THEN_ELSE(IS_NOT_NULL(avg1),xsd:decimal,xsd:integer),'
        "xsd:integer))]\n   NATIVE [avg1]"
    )
    native = 'SELECT AVG(r1."score") AS "avg1" FROM games r1'
    asked = f"SELECT (COALESCE(AVG(?v), 0) AS ?a) WHERE {{ {READ} }}"
    sql, head = without_filled_averages(asked, native, own)
    assert (sql, head) == (native, own.replace('COALESCE2(avg1,"0"^^BIGINT)', "avg1"))
    assert 'COALESCE2(DECIMAL(38, 18)ToVARCHAR(avg1),"0"^^VARCHAR)' in head
    # In the SQL too: a sum of the groups' averages, those of no value asked for as 0.
    text = (
        "SELECT CAST(COALESCE(CAST(COALESCE(AVG(r1.\"score\"),0) AS VARCHAR),'0') AS BIGINT) "
        'AS "v0" FROM games r1'
    )
    sql, _ = without_filled_averages(asked, text, None)
    assert shown(sql, rows=[]) == [(0.0,)]


@pytest.mark.parametrize(
    "asked",
    [
        f"SELECT (IF(BOUND(?m), ?m, 0) AS ?a) WHERE {{ {{ SELECT (AVG(?v) AS ?m) "
        f"WHERE {{ {READ} }} }} }}",
        f"SELECT ?n WHERE {{ {{ SELECT (AVG(?v) AS ?m) WHERE {{ {READ} }} }} "
        "BIND(?m * 2 AS ?n) FILTER(!BOUND(?n)) }",
    ],
)
def test_a_sparql_that_asks_whether_an_average_is_bound_is_left_as_ontop_answers_it(asked):
    """Always true to Ontop, so the test is gone from what it writes: no average is told
    from the 0 the SPARQL puts in its place."""
    native = 'SELECT COALESCE(AVG(r1."score"),0) AS "avg1" FROM games r1'
    assert without_filled_averages(asked, native, HEAD) == (native, HEAD)


@pytest.mark.parametrize(
    "asked",
    [
        "SELECT (AVG(?v) AS ?a) WHERE { ?r <urn:x:score> ?v OPTIONAL { ?r <urn:x:left> ?w } "
        "FILTER(!BOUND(?w)) }",
        "SELECT ?a WHERE { { SELECT (AVG(?v) AS ?a) (MIN(?v) AS ?m) WHERE { ?r <urn:x:score> ?v } }"
        " FILTER(!BOUND(?m)) }",
    ],
)
def test_another_variable_tested_is_no_reason_to_leave_the_zero(asked):
    """A least value of nothing is unbound to Ontop too."""
    native = 'SELECT COALESCE(AVG(r1."score"),0) AS "avg1" FROM games r1'
    assert shown(without_filled_averages(asked, native, None)[0], rows=[]) == [(None,)]


def test_a_sum_of_no_rows_and_a_value_no_average_makes_are_left_as_they_were():
    head = HEAD.replace("avg1", "sum1")
    sums = 'SELECT SUM(r1."score") AS "sum1", COALESCE(SUM(r1."score"),0) AS "v0" FROM games r1'
    assert without_filled_averages(PLAIN, sums, head) == (sums, head)
    other = (
        'SELECT COALESCE(r3."n",0) AS "v0" FROM (SELECT AVG(r1."score") AS "avg1", COUNT(*) '
        'AS "n" FROM games r1) r3, (SELECT COUNT(*) AS "avg1" FROM games r2) r4 '
        'WHERE COALESCE(r4."avg1",0) > COALESCE(r1."avg1",0)'
    )
    assert without_filled_averages(PLAIN, other, None) == (other, None)
    # A default that is not SPARQL's 0 is nobody's but the writer's.
    five = 'SELECT COALESCE(AVG(r1."score"),5) AS "v0", COALESCE(AVG(r1."score"),\'0\') FROM t r1'
    assert without_filled_averages(PLAIN, five, None) == (five, None)
    assert without_filled_averages(PLAIN, "SELECT FROM (", HEAD) == ("SELECT FROM (", HEAD)


def test_an_average_in_every_arm_of_a_union_is_one_and_in_one_arm_is_not():
    each = (
        'SELECT MAX(COALESCE(r5."m",0)) AS "v0" FROM ((SELECT AVG(r1."score") AS "m" FROM games '
        'r1 WHERE r1."team" = \'blue\')UNION ALL (SELECT {} AS "n" FROM games r2 '
        "WHERE r2.\"team\" = 'blue')) r5"
    )
    both = each.format('AVG(r2."score")')
    assert shown(both) == [(0.0,)]
    assert shown(without_filled_averages(PLAIN, both, None)[0]) == [(None,)]
    counted = each.format("COUNT(*)")
    assert without_filled_averages(PLAIN, counted, None) == (counted, None)
    fewer = each.replace('SELECT AVG(r1."score") AS "m"', 'SELECT 1 AS "k", AVG(r1."score") AS "m"')
    assert without_filled_averages(PLAIN, fewer.format("1"), None) == (fewer.format("1"), None)


def test_the_head_casts_an_average_to_a_whole_number_only_with_its_zero():
    """In the head as in the SQL, for each type an average has."""
    native = 'SELECT AVG(r1."score") AS "avg1", MAX(r1."score") AS "max1" FROM games r1'
    for kind in ("DECIMAL(38, 18)", "DOUBLE PRECISION", "DOUBLE"):
        head = f'CONSTRUCT [a] [a/RDF({kind}ToBIGINT(COALESCE2(avg1,"0"^^BIGINT)),xsd:integer)]'
        _, read = without_filled_averages(PLAIN, native, head)
        assert read == "CONSTRUCT [a] [a/RDF(avg1,xsd:integer)]"
    other = 'CONSTRUCT [a] [a/RDF(DOUBLEToBIGINT(COALESCE2(max1,"0"^^BIGINT)),xsd:integer)]'
    assert without_filled_averages(PLAIN, native, other) == (native, other)
