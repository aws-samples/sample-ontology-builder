"""A number Ontop writes as a text (its values of two types: IF(?r > 1, ?r, 1)) is read as the
number it is, every value of it together, and a number in a text is written in digits. The SQL
is what Ontop 5 writes for a table of its own names; it runs as the warehouse runs it, which
refuses a CASE of a number and a text (trino_duckdb.py)."""

from decimal import Decimal

import pytest
import sqlglot
from test_query_semantics import column, loaded, snapshot, table
from trino_duckdb import to_duckdb

from core.knowledge.ontop_rows import expand, relation_name, relation_schema
from core.query.exact_numbers import column_types, exact_numbers
from core.query.number_texts import digits, number
from core.query.ontop_head import Unread, projected

FERRIES = table(
    "harbor.ferries",
    [
        column("ferry", "string", "identifier"),
        column("line", "string", "dimension"),
        column("seats", "bigint", "measure"),
        column("fare", "decimal(8,2)", "measure"),
        column("knots", "double", "measure"),
        column("berth", "bigint", "dimension"),
        column("sailed", "date", "dimension"),
    ],
    grain_columns=["ferry"],
    key_columns=["ferry"],
    key_verified=True,
)
KNOWN = snapshot([FERRIES])
ROWS = {
    "harbor.ferries": [
        ("f1", "north", 200, Decimal("12.50"), 12.5, 7, "2026-03-01"),
        ("f2", "north", 50, Decimal("8.10"), 20.0, 7, "2026-03-02"),
        ("f3", "south", 400, Decimal("0.40"), 9.25, 12, None),
    ]
}
RELATION = f'"{relation_schema(KNOWN)}"."{relation_name(FERRIES)}"'
PER_100 = 'CAST(r1."seats" AS DECIMAL(38, 18)) / CAST(100 AS DECIMAL(38, 18))'
AT_LEAST_ONE = (
    f"CASE WHEN (({PER_100}) > CAST(1 AS DECIMAL(38, 18))) THEN CAST(({PER_100}) AS VARCHAR) "
    "ELSE '1' END"
)


def _answered(native: str, head: str | None = None) -> list[tuple]:
    """The rows of Ontop's SQL (and of its head over it) as they run."""
    sql = exact_numbers(expand(native, KNOWN).sql, KNOWN)
    if head is not None:
        sql = projected(head, sql, column_types(KNOWN)).sql("trino")
    return loaded(KNOWN, ROWS).sql(to_duckdb(sql)).fetchall()


def _head(term: str, *native: str) -> str:
    return f"ans1(v)\nCONSTRUCT [v] [v/{term}]\n   NATIVE [{', '.join(native)}]"


def test_the_larger_of_a_quotient_and_one_is_a_number_on_every_row():
    native = f'SELECT r1."ferry" AS "f", {AT_LEAST_ONE} AS "v0" FROM {RELATION} r1 ORDER BY 1'
    assert _answered(native) == [("f1", 2.0), ("f2", 1.0), ("f3", 4.0)]
    kinds = "IF_THEN_ELSE(IS_NOT_NULL(f),xsd:decimal,xsd:integer)"
    assert _answered(native, _head(f"RDF(v0,{kinds})", "f", "v0")) == [(2.0,), (1.0,), (4.0,)]


def test_what_orders_sums_or_compares_such_a_text_reads_the_number():
    ordered = (
        f'SELECT r1."ferry" AS "f", {AT_LEAST_ONE} AS "v0" FROM {RELATION} r1 '
        f"ORDER BY CAST({AT_LEAST_ONE} AS DECIMAL(38, 18)) DESC NULLS LAST LIMIT 2"
    )
    assert _answered(ordered) == [("f3", 4.0), ("f1", 2.0)]
    summed = f'SELECT SUM(CAST({AT_LEAST_ONE} AS DECIMAL(38, 18))) AS "s" FROM {RELATION} r1'
    assert _answered(summed) == [(7.0,)]
    counted = f"SELECT COUNT(*) AS \"n\" FROM {RELATION} r1 WHERE {AT_LEAST_ONE} = '1'"
    assert _answered(counted) == [(1,)]
    # Beside a text it is compared as people write it: 2, not the engine's own 2.0.
    written = f'SELECT r1."ferry" AS "f" FROM {RELATION} r1 WHERE CAST(({PER_100}) AS VARCHAR) = '
    assert _answered(written + "'2'") == [("f1",)]
    assert _answered(written + "CONCAT('', '2') ORDER BY r1.\"ferry\"") == [("f1",)]


@pytest.mark.parametrize(
    ("figure", "shown"),
    [
        (f"ROUND(({PER_100}))", [2.0, 1.0, 4.0]),
        (
            f"(ROUND((({PER_100}) * CAST(10 AS DECIMAL(38, 18)))) / CAST(10 AS DECIMAL(38, 18)))",
            [2.0, 0.5, 4.0],
        ),
        ('SUM(r1."seats")', [200, 50, 400]),
        ('CAST(r1."seats" AS BIGINT)', ["200", "50", "400"]),
    ],
)
def test_a_figure_cast_to_text_is_the_number_and_a_column_s_own_is_not(figure, shown):
    """A ratio rounded (ROUND(?a / ?b)) came as a text: 5115120.0, and 1.2345678E7 above ten
    million (2026-12-31)."""
    for made in (
        f"CAST({figure} AS VARCHAR)",
        f"CASE WHEN TRUE THEN CAST({figure} AS VARCHAR) END",
    ):
        native = f'SELECT {made} AS "v0" FROM {RELATION} r1 GROUP BY r1."ferry", r1."seats" '
        got = [v for (v,) in _answered(native + 'ORDER BY r1."ferry"')]
        assert got == shown and [type(v) for v in got] == [type(v) for v in shown]


def test_a_decimal_beside_a_zero_stays_exact():
    """COALESCE(?fare, 0) read as a number to add to: 12.50 + 0.40 in decimals, no double."""
    zeroed = "CAST(COALESCE(CAST(r1.\"fare\" AS VARCHAR), '0') AS DECIMAL(38, 18))"
    [(total,)] = _answered(f'SELECT SUM({zeroed}) AS "s" FROM {RELATION} r1')
    assert str(total) == "21.00"


def test_values_of_three_ways_are_one_type():
    native = (
        f'SELECT r1."ferry" AS "f", CASE WHEN (r1."seats" > 300) THEN CAST(({PER_100}) AS VARCHAR) '
        'ELSE CASE WHEN (r1."seats" > 100) THEN CAST(r1."seats" AS VARCHAR) ELSE \'0\' END END '
        f'AS "v0" FROM {RELATION} r1 ORDER BY 1'
    )
    assert _answered(native) == [("f1", 200.0), ("f2", 0.0), ("f3", 4.0)]


def test_a_number_on_one_row_and_a_word_on_another_are_both_texts():
    native = (
        f'SELECT r1."ferry" AS "f", CASE WHEN (r1."seats" > 60) THEN CAST(({PER_100}) AS VARCHAR) '
        f"ELSE 'small' END AS \"v0\" FROM {RELATION} r1 ORDER BY 1"
    )
    assert _answered(native) == [("f1", "2"), ("f2", "small"), ("f3", "4")]


@pytest.mark.parametrize("other", ["'007'", "'1,000'", "''", "'1.'", 'r1."line"'])
def test_a_text_that_writes_no_number_keeps_the_others_texts(other):
    native = (
        f'SELECT CASE WHEN (r1."seats" > 60) THEN CAST(r1."seats" AS VARCHAR) ELSE {other} END '
        f'AS "v0" FROM {RELATION} r1 ORDER BY r1."ferry"'
    )
    assert [type(v) for (v,) in _answered(native)] == [str, str, str]


def test_a_code_of_digits_cast_to_text_stays_its_text():
    native = f'SELECT CAST(r1."berth" AS VARCHAR) AS "v0" FROM {RELATION} r1 ORDER BY r1."ferry"'
    assert _answered(native) == [("7",), ("7",), ("12",)]


def test_a_number_joined_to_a_text_is_written_in_digits():
    """The engine writes a DOUBLE in exponents, from ten million on (Athena) or every one."""
    joined = f"SELECT (CAST(({PER_100}) AS VARCHAR) || ' h') AS \"v0\" FROM {RELATION} r1"
    assert _answered(joined + ' ORDER BY r1."ferry"') == [("2 h",), ("0.5 h",), ("4 h",)]
    speeds = f'SELECT r1."knots" AS "k", r1."fare" AS "p", r1."seats" AS "n" FROM {RELATION} r1'
    term = (
        'RDF(||5(DOUBLE PRECISIONToVARCHAR(k)," kn "^^VARCHAR,DECIMALToVARCHAR(p)," "^^VARCHAR,'
        "BIGINTToVARCHAR(n)),xsd:string)"
    )
    assert _answered(speeds + ' ORDER BY r1."ferry"', _head(term, "k", "p", "n")) == [
        ("12.5 kn 12.50 200",),
        ("20 kn 8.10 50",),
        ("9.25 kn 0.40 400",),
    ]


def test_a_column_an_inner_query_now_gives_as_a_number_is_read_as_one_or_written():
    inner = f'(SELECT r1."ferry" AS "f", {AT_LEAST_ONE} AS "v0" FROM {RELATION} r1) r2'
    shown = f'SELECT COALESCE(r2."v0", \'0\') AS "v" FROM {inner} ORDER BY r2."f"'
    assert _answered(shown) == [(2.0,), (1.0,), (4.0,)]
    joined = f'SELECT (r2."v0" || \'x\') AS "v" FROM {inner} ORDER BY r2."f"'
    assert _answered(joined) == [("2x",), ("1x",), ("4x",)]
    worded = (
        'SELECT CASE WHEN (r2."f" = \'f2\') THEN \'none\' ELSE r2."v0" END AS "v" '
        f'FROM {inner} ORDER BY r2."f"'
    )
    assert _answered(worded) == [("2",), ("none",), ("4",)]
    head = _head('RDF(||2(v0,"x"^^VARCHAR),xsd:string)', "v0")
    assert _answered(f'SELECT {AT_LEAST_ONE} AS "v0" FROM {RELATION} r1 ORDER BY 1', head) == [
        ("1x",),
        ("2x",),
        ("4x",),
    ]


def test_the_queries_of_a_set_operation_keep_the_texts_they_share():
    """One gives a quotient's text, the other a word's or a count's: a column of both is a text,
    and the head reads the number of it where its types are all numbers."""
    native = (
        f'SELECT CAST(({PER_100}) AS VARCHAR) AS "v0" FROM {RELATION} r1 UNION ALL '
        f'(SELECT CAST(r1."seats" AS VARCHAR) AS "v0" FROM {RELATION} r1)'
    )
    tree = sqlglot.parse_one(expand(native, KNOWN).sql, dialect="trino")
    shared = [s.selects[0].this.sql("trino") for s in (tree.this, tree.expression.this)]
    assert [made.startswith("CAST(") and made.endswith(" AS VARCHAR)") for made in shared] == [
        True,
        True,
    ]
    both = f'SELECT r3."v0" AS "v0", COUNT(*) AS "n" FROM ({native}) r3 GROUP BY r3."v0"'
    numbers = "IF_THEN_ELSE(IS_NOT_NULL(n),xsd:decimal,xsd:integer)"
    got = {v for (v,) in _answered(both, _head(f"RDF(v0,{numbers})", "v0", "n"))}
    assert got == {2.0, 0.5, 4.0, 200.0, 50.0, 400.0}


TOTALS = (
    f'SELECT r1."line" AS "l", SUM(CASE WHEN (r1."seats" > 300) THEN r1."fare" ELSE NULL END) '
    f'AS "s", COUNT(r1."sailed") AS "n" FROM {RELATION} r1 GROUP BY r1."line" ORDER BY 1'
)
NUMBER = "IF_THEN_ELSE(IS_NOT_NULL(s),xsd:decimal,xsd:integer)"


@pytest.mark.parametrize(
    ("term", "shown"),
    [
        # A zero where a sum is none.
        (f'RDF(COALESCE2(DECIMALToVARCHAR(s),"0"^^VARCHAR),{NUMBER})', ["0.00", "0.40"]),
        (f'RDF(COALESCE2(DECIMALToVARCHAR(s),"0.0"^^VARCHAR),{NUMBER})', ["0.00", "0.40"]),
        # Values written out and nothing else, told apart by their type.
        (
            'RDF(IF_THEN_ELSE(NUM_GT(n,"1"^^BIGINT),"1"^^VARCHAR,"0"^^VARCHAR),xsd:integer)',
            [1, 0],
        ),
        (
            'RDF(IF_THEN_ELSE(NUM_GT(n,"1"^^BIGINT),"1"^^VARCHAR,"0"^^VARCHAR),xsd:string)',
            ["1", "0"],
        ),
        # What a condition reads a text as, a number too.
        (
            "RDF(BIGINTToVARCHAR(n),IF_ELSE_NULL(NUM_GT(VARCHARToBIGINT(COALESCE2(BIGINTToVARCHAR("
            'n),"0"^^VARCHAR)),"0"^^BIGINT),xsd:integer))',
            [2, None],
        ),
        # A number on one row and a word on another.
        (
            'RDF(COALESCE2(DECIMALToVARCHAR(s),"none"^^VARCHAR),IF_THEN_ELSE(IS_NOT_NULL(s),'
            "xsd:decimal,xsd:string))",
            ["none", "0.40"],
        ),
        (
            'RDF(l,IF_ELSE_NULL(STRICT_EQ2(BIGINTToVARCHAR(n),"2"^^VARCHAR),xsd:string))',
            ["north", None],
        ),
    ],
)
def test_the_head_gives_the_values_of_a_choice_one_type(term, shown):
    got = [v for (v,) in _answered(TOTALS, _head(term, "l", "s", "n"))]
    assert [str(v) if isinstance(v, Decimal) else v for v in got] == shown
    assert [type(v) for v in got] == [
        Decimal if isinstance(v, Decimal) else type(s) for v, s in zip(got, shown, strict=True)
    ]


@pytest.mark.parametrize(
    ("bound", "kept"),
    [
        # Ontop says the type of none of these columns: each is compared as it is.
        ('STRICT_EQ2(b,"true"^^BOOLEAN)', ["f1"]),
        ('NUM_GT(n,"60"^^BIGINT)', ["f1", "f3"]),
        ('STRICT_EQ2(n,"50"^^BIGINT)', ["f2"]),
        ('NUM_GT(COALESCE2(n,"0"^^BIGINT),"60"^^BIGINT)', ["f1", "f3"]),
        # A text of one, and a text of the other.
        ('STR_NON_STRICT_EQ(f,"f2"^^VARCHAR)', ["f2"]),
        ('STR_NON_STRICT_EQ(BIGINTToVARCHAR(n),"50"^^VARCHAR)', ["f2"]),
        ('STRICT_EQ2(COALESCE2(BIGINTToVARCHAR(n),"none"^^VARCHAR),"50"^^VARCHAR)', ["f2"]),
        ('IS_NOT_NULL(COALESCE2(BIGINTToVARCHAR(n),"none"^^VARCHAR))', ["f1", "f2", "f3"]),
    ],
)
def test_a_condition_compares_a_column_as_what_it_is(bound, kept):
    """The kinds of these columns are not known (no table's types are given)."""
    native = (
        "SELECT t.f AS f, t.n AS n, t.b AS b FROM (VALUES ('f1', 200, TRUE), ('f2', 50, FALSE), "
        "('f3', 400, NULL)) AS t(f, n, b)"
    )
    made = projected(_head(f"RDF(f,IF_ELSE_NULL({bound},xsd:string))", "f", "n", "b"), native)
    rows = loaded(KNOWN, {}).sql(to_duckdb(made.sql("trino"))).fetchall()
    assert [v for (v,) in rows if v is not None] == kept


def test_a_day_beside_a_text_is_a_text_and_a_moment_is_passed_on():
    native = f'SELECT r1."sailed" AS "d", r1."ferry" AS "f" FROM {RELATION} r1 ORDER BY 2'
    day = _head('RDF(COALESCE2(DATEToVARCHAR(d),"2026-01-01"^^VARCHAR),xsd:date)', "d", "f")
    assert _answered(native, day) == [("2026-03-01",), ("2026-03-02",), ("2026-01-01",)]
    both = _head("RDF(COALESCE2(DATEToVARCHAR(d),DATEToVARCHAR(d)),xsd:date)", "d", "f")
    assert [str(v) for (v,) in _answered(native, both)] == ["2026-03-01", "2026-03-02", "None"]
    moment = _head('RDF(COALESCE2(TIMESTAMPToVARCHAR(d),"none"^^VARCHAR),xsd:string)', "d", "f")
    with pytest.raises(Unread, match="written as text otherwise"):
        projected(moment, native, column_types(KNOWN))


def test_a_native_text_whose_types_are_numbers_is_cast_to_one():
    """Values of two types written out by the native query (1000 and 0, grouped by)."""
    native = (
        'SELECT r3."v0" AS "v0", COUNT(*) AS "n" FROM (SELECT CASE WHEN (r1."seats" > 100) '
        f"THEN '1000' ELSE '0' END AS \"v0\" FROM {RELATION} r1) r3 GROUP BY r3.\"v0\" ORDER BY 1"
    )
    assert _answered(native, _head("RDF(v0,xsd:integer)", "v0", "n")) == [(0,), (1000,)]
    shown = _answered(native, _head("RDF(v0,xsd:decimal)", "v0", "n"))
    assert shown == [(0.0,), (1000.0,)] and isinstance(shown[0][0], float)
    assert _answered(native, _head("RDF(v0,xsd:string)", "v0", "n")) == [("0",), ("1000",)]
    # A constant no number: the head and its types do not agree.
    broken = _head('RDF(COALESCE2(v0,"n/a"^^VARCHAR),xsd:integer)', "v0", "n")
    with pytest.raises(Unread, match="a number written otherwise"):
        projected(broken, native, column_types(KNOWN))


@pytest.mark.parametrize(
    ("native", "cast"),
    [
        ("SELECT '1' AS v0", True),
        ("SELECT CASE WHEN t.x > 1 THEN '1' ELSE NULL END AS v0 FROM t", True),
        ("SELECT r.v AS v0 FROM (SELECT CAST(t.x AS VARCHAR) AS v FROM t) AS r", True),
        ("SELECT r.v AS v0 FROM (SELECT '1' AS v UNION ALL (SELECT '2' AS w)) AS r", True),
        # What is not told is left as it is: a number may be there already.
        ("SELECT NULL AS v0", False),
        ("SELECT t.x AS v0 FROM t", False),
        ("SELECT CASE WHEN t.x > 1 THEN '1' ELSE t.y END AS v0 FROM t", False),
        ("SELECT r.v AS v0 FROM (SELECT '1' AS v UNION ALL (SELECT t.x FROM t)) AS r", False),
        ("SELECT r.v AS v0 FROM (SELECT * FROM t) AS r", False),
        ("SELECT r.v AS v0 FROM (SELECT '1' AS v, '2' AS v) AS r", False),
        ("SELECT * FROM t", False),
        ("SELECT 1 AS v0", False),
    ],
)
def test_only_a_column_known_to_be_a_text_is_cast_to_the_number_it_writes(native, cast):
    made = projected(_head("RDF(v0,xsd:integer)", "v0"), native).selects[0].this
    assert made.sql("trino") == ('CAST("ontop"."v0" AS BIGINT)' if cast else '"ontop"."v0"')


@pytest.mark.parametrize(
    ("text", "read"),
    [
        ("0", "0"),
        ("-5", "-5"),
        ("1.0", "1"),
        ("12.50", "12.50"),
        ("1.0E3", "1.0E3"),
        ("007", None),
        ("1,000", None),
        (" 1", None),
        ("", None),
        ("NaN", None),
        ("1.", None),
    ],
)
def test_the_number_a_text_writes(text, read):
    found = number(text)
    assert (None if found is None else found.sql("trino")) == read


@pytest.mark.parametrize(
    ("value", "written"),
    [
        ("12.5", "12.5"),
        ("100", "100"),
        ("0", "0"),
        ("-3.0", "-3"),
        ("0.1 + 0.2", "0.3"),
        ("1.0 / 3", "0.3333333333"),
        ("1200", "1200"),
        ("NULL", None),
    ],
)
def test_a_double_in_digits(value, written):
    made = digits(sqlglot.parse_one(f"CAST({value} AS DOUBLE)", dialect="trino"), "double")
    db = loaded(KNOWN, {})
    [(got,)] = db.sql(to_duckdb(f"SELECT {made.sql('trino')} AS v")).fetchall()
    assert got == written
