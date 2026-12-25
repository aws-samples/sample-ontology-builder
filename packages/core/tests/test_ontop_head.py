"""An Ontop answer's columns are the SPARQL's variables, made as Ontop's head makes each
from its native SQL's columns (query/ontop_head.py). Run on DuckDB as Trino runs it."""

import sys
from pathlib import Path

import duckdb
import pytest
import sqlglot
from sqlglot import exp

from core.query.ontop_head import Unread, parse, projected
from core.query.row_cap import at_most

sys.path.insert(0, str(Path(__file__).parent))
from trino_duckdb import to_duckdb


def _rows(head: str, native: str) -> list[tuple]:
    query = projected(head, native)
    return duckdb.connect().sql(to_duckdb(query.sql(dialect="trino"))).fetchall()


ORDERED = (
    "ans1(k, n)\nCONSTRUCT [k, n] [k/RDF(k0,xsd:string), n/RDF(n0,xsd:integer)]\nNATIVE [k0, n0]"
)


def test_native_order_reaches_the_wrapper_before_the_1001_row_cap():
    # The best rows are beyond the first 1,001 incoming rows. Sorting only the
    # returned page, or depending on an uncapped inner ORDER BY, cannot select them.
    values = ", ".join(f"('k{i:04}', {i})" for i in range(1505))
    native = (
        f"SELECT t.k AS k0, t.n AS n0 FROM (VALUES {values}) AS t(k, n) "
        "ORDER BY n0 DESC NULLS LAST, k0 ASC NULLS LAST"
    )
    query = projected(ORDERED, native)
    capped = sqlglot.parse_one(at_most(query.sql("trino"), 1001), dialect="trino")
    assert capped.args["order"] == query.args["order"]
    assert capped.args["order"].expressions[0].this == exp.column("n0", table="ontop", quoted=True)
    assert int(capped.args["limit"].expression.this) == 1001
    got = duckdb.connect().sql(to_duckdb(capped.sql("trino"))).fetchall()
    assert got == [(f"k{i:04}", i) for i in range(1504, 503, -1)]


@pytest.mark.parametrize("rank", ["n0", "SUM(t.v)", "2", "COALESCE(n0, 0)"])
def test_order_by_an_aggregate_alias_expression_or_position_is_preserved(rank):
    native = (
        "SELECT t.k AS k0, SUM(t.v) AS n0 "
        "FROM (VALUES ('c', 1), ('b', 2), ('a', 3), ('b', 1), (NULL, 3), ('z', NULL)) AS t(k, v) "
        f"GROUP BY t.k ORDER BY {rank} DESC NULLS LAST, k0 ASC NULLS LAST"
    )
    assert _rows(ORDERED, native) == [("a", 3), ("b", 3), (None, 3), ("c", 1), ("z", None)]
    query = projected(ORDERED, native)
    assert [key.args["nulls_first"] for key in query.args["order"].expressions] == [False, False]


def test_native_limit_offset_and_null_order_stay_inside_the_unchanged_native_query():
    # The head changes output order: native ordinal 2 must not become output ordinal 2.
    head = ORDERED.replace("ans1(k, n)", "ans1(n, k)")
    native = (
        "SELECT t.k AS k0, t.n AS n0 FROM "
        "(VALUES ('b', NULL), ('a', NULL), ('z', 3), ('x', 2), ('y', 2), ('c', 1)) AS t(k, n) "
        "ORDER BY 2 DESC NULLS FIRST, 1 ASC NULLS LAST LIMIT 3 OFFSET 1"
    )
    query = projected(head, native)
    inner = query.args["from_"].this.this
    assert inner == sqlglot.parse_one(native, dialect="trino")
    assert query.args.get("limit") is None and query.args.get("offset") is None
    keys = query.args["order"].expressions
    assert [key.this.name for key in keys] == ["n0", "k0"]
    assert [key.args["desc"] for key in keys] == [True, False]
    assert [key.args["nulls_first"] for key in keys] == [True, False]
    assert _rows(head, native) == [(None, "b"), (3, "z"), (2, "x")]


def test_an_exposed_native_sort_column_need_not_be_in_the_sparql_projection():
    head = "ans1(k)\nCONSTRUCT [k] [k/RDF(k0,xsd:string)]\nNATIVE [k0, hidden0]"
    native = (
        "SELECT DISTINCT t.k AS k0, t.n AS hidden0 "
        "FROM (VALUES ('a', 1), ('b', 3), ('b', 3), ('c', 2)) AS t(k, n) "
        "ORDER BY hidden0 DESC"
    )
    query = projected(head, native)
    assert len(query.expressions) == 1
    assert query.args["from_"].this.this == sqlglot.parse_one(native, dialect="trino")
    assert query.args["order"].expressions[0].this.name == "hidden0"
    assert _rows(head, native) == [("b",), ("c",), ("a",)]


def test_lifting_order_does_not_change_a_nested_selection():
    head = "ans1(n)\nCONSTRUCT [n] [n/RDF(n0,xsd:integer)]\nNATIVE [n0]"
    native = (
        "SELECT picked.n AS n0 FROM "
        "(SELECT t.n FROM (VALUES (0), (1), (2), (3), (4), (5), (6)) AS t(n) "
        "ORDER BY t.n ASC LIMIT 4 OFFSET 2) AS picked ORDER BY n0 DESC LIMIT 2"
    )
    query = projected(head, native)
    assert query.args["from_"].this.this == sqlglot.parse_one(native, dialect="trino")
    assert _rows(head, native) == [(5,), (4,)]


def test_a_set_query_keeps_its_output_order_without_reading_one_branchs_source():
    head = "ans1(n)\nCONSTRUCT [n] [n/RDF(n0,xsd:integer)]\nNATIVE [n0]"
    native = "SELECT 1 AS n0 UNION ALL SELECT 3 AS n0 UNION ALL SELECT 2 AS n0 ORDER BY 1 DESC"
    assert _rows(head, native) == [(3,), (2,), (1,)]


def test_a_projected_date_truncation_can_be_repeated_in_the_explicit_order():
    head = "ans1(month)\nCONSTRUCT [month] [month/RDF(d0,xsd:date)]\nNATIVE [d0]"
    native = (
        "SELECT DATE_TRUNC('month', t.day) AS d0 "
        "FROM (VALUES (DATE '2026-01-23'), (DATE '2026-03-09')) AS t(day) "
        "ORDER BY DATE_TRUNC('month', t.day) DESC"
    )
    query = projected(head, native)
    assert query.args["order"].expressions[0].this == exp.column("d0", table="ontop", quoted=True)
    assert [str(row[0])[:10] for row in _rows(head, native)] == ["2026-03-01", "2026-01-01"]


def test_a_volatile_expression_is_not_recomputed_or_matched_but_its_alias_can_be_ordered():
    head = "ans1(value)\nCONSTRUCT [value] [value/RDF(v0,xsd:double)]\nNATIVE [v0]"
    with pytest.raises(Unread, match="ORDER BY"):
        projected(head, "SELECT RAND() AS v0 FROM t ORDER BY RAND()")
    query = projected(head, "SELECT RAND() AS v0 FROM t ORDER BY v0")
    assert query.args["order"].expressions[0].this == exp.column("v0", table="ontop", quoted=True)


@pytest.mark.parametrize(
    "order",
    ["t.hidden", "SUM(t.hidden)", "2", "0", "(SELECT MAX(n) FROM other)", "RAND()"],
)
def test_an_order_without_an_exposed_native_value_is_refused_instead_of_lost(order):
    head = "ans1(k)\nCONSTRUCT [k] [k/RDF(k0,xsd:string)]\nNATIVE [k0]"
    with pytest.raises(Unread, match="ORDER BY"):
        projected(head, f"SELECT t.k AS k0 FROM t ORDER BY {order}")


# item_type_share as Ontop wrote it: three variables over six native columns,
# the share's value bound only where its condition holds.
SHARE = (
    "ans1(item_type, total_amount, share)\n"
    "CONSTRUCT [item_type, total_amount, share] [total_amount/RDF(DOUBLE PRECISIONToVARCHAR"
    "(sum2),xsd:double), item_type/RDF(item_type1m98,xsd:string), share/RDF(v3,IF_ELSE_NULL("
    'AND4(IS_NOT_NULL(v2),IS_NOT_NULL(sum3),IS_NOT_NULL(v0),OR2(STRICT_EQ2(v2,"0"^^BIGINT),'
    'STRICT_EQ2(v2,"1"^^BIGINT))),CASE5_UNORDERED(STRICT_EQ2(v2,"0"^^BIGINT),xsd:double,'
    'STRICT_EQ2(v2,"1"^^BIGINT),xsd:double,NULL)))]\n'
    "   NATIVE [item_type1m98, sum2, sum3, v0, v2, v3]"
)
SHARE_SQL = (
    "SELECT * FROM (VALUES ('A', 30.0, 30.0, 100.0, 0, 0.3), ('B', 70.0, 70.0, 100.0, 1, 0.7),"
    " ('C', 5.0, 5.0, 100.0, 2, 0.05)) AS t (item_type1m98, sum2, sum3, v0, v2, v3)"
)


def test_the_answer_s_columns_are_the_sparql_s_variables_in_its_order():
    """Six native columns, three variables: each named as the SPARQL names it, in its
    order, the columns that only decide a value's binding left out."""
    query = projected(SHARE, SHARE_SQL)
    assert [c.alias for c in query.expressions] == ["item_type", "total_amount", "share"]
    got = [(t, float(a), None if s is None else float(s)) for t, a, s in _rows(SHARE, SHARE_SQL)]
    assert sorted(got) == [("A", 30.0, 0.3), ("B", 70.0, 0.7), ("C", 5.0, None)]


def test_a_value_whose_datatype_is_null_is_unbound():
    """RDF(v, IF_ELSE_NULL(c, type)): v where c holds, else no value (a NULL), as Ontop
    leaves the variable unbound; a type from a CASE whose default is NULL, likewise."""
    head = (
        "ans1(ratio)\n"
        "CONSTRUCT [ratio] [ratio/RDF(v0,IF_ELSE_NULL(AND2(NOT(NUM_NON_STRICT_EQ("
        'v2,"0.0"^^BIGINT)),IS_NOT_NULL(v2)),xsd:decimal))]\n   NATIVE [v0, v2]'
    )
    sql = "SELECT * FROM (VALUES (0.5, 2), (9.0, 0), (1.0, NULL)) AS t (v0, v2)"
    assert [None if v is None else float(v) for (v,) in _rows(head, sql)] == [0.5, None, None]


@pytest.mark.parametrize(
    ("bound", "shown"),
    [
        ("IS_TRUE(v1)", [1.0, None, None]),
        ("NOT(IS_TRUE(v1))", [None, 2.0, None]),
        ("IS_NOT_NULL(IS_TRUE(v1))", [1.0, 2.0, None]),
        ("AND2(IS_NOT_NULL(v0),NOT(IS_TRUE(v1)))", [None, 2.0, None]),
        ("OR2(IS_TRUE(v1),NOT(IS_TRUE(v1)))", [1.0, 2.0, None]),
    ],
)
def test_a_true_or_false_column_is_unknown_where_it_has_no_value(bound, shown):
    """IS_TRUE(v) is Ontop's name for a true/false column read as a condition: the column, of
    no value where it has none, never SQL's IS TRUE. A value is unbound where nothing says
    whether it is so."""
    head = (
        f"ans1(n)\nCONSTRUCT [n] [n/RDF(v0,IF_ELSE_NULL({bound},xsd:double))]\n   NATIVE [v0, v1]"
    )
    sql = "SELECT * FROM (VALUES (1.0, TRUE), (2.0, FALSE), (3.0, NULL)) AS t (v0, v1)"
    assert [None if n is None else float(n) for (n,) in _rows(head, sql)] == shown


@pytest.mark.parametrize(
    ("bound", "shown"),
    [
        ('IS_NOT_NULL(NUM_NON_STRICT_EQ(v1,"2"^^BIGINT))', [1.0, 2.0, None]),
        ('STRICT_EQ2(NUM_NON_STRICT_EQ(v1,"2"^^BIGINT),"true"^^BOOLEAN)', [None, 2.0, None]),
        ("IS_NOT_NULL(NOT(IS_NOT_NULL(v1)))", [1.0, 2.0, 3.0]),
    ],
)
def test_a_test_of_a_test_is_written_in_parentheses_of_its_own(bound, shown):
    head = (
        f"ans1(n)\nCONSTRUCT [n] [n/RDF(v0,IF_ELSE_NULL({bound},xsd:double))]\n   NATIVE [v0, v1]"
    )
    sql = "SELECT * FROM (VALUES (1.0, 1), (2.0, 2), (3.0, NULL)) AS t (v0, v1)"
    assert [None if n is None else float(n) for (n,) in _rows(head, sql)] == shown


def test_a_cast_to_text_is_left_out_and_another_is_kept():
    """BIGINTToVARCHAR is how Ontop writes a literal: the value keeps its type. A double
    to BIGINT inside a condition is a cast of the value."""
    head = (
        "ans1(n, whole)\n"
        "CONSTRUCT [n, whole] [n/RDF(BIGINTToVARCHAR(v0),xsd:integer), whole/RDF(v1,IF_ELSE_NULL("
        'NUM_NON_STRICT_EQ(DOUBLE PRECISIONToBIGINT(v1),"2"^^BIGINT),xsd:double))]\n'
        "   NATIVE [v0, v1]"
    )
    sql = "SELECT * FROM (VALUES (7, 2.0), (8, 3.0)) AS t (v0, v1)"
    assert [(n, None if w is None else float(w)) for n, w in _rows(head, sql)] == [
        (7, 2.0),
        (8, None),
    ]


def test_a_type_name_with_its_own_parentheses_is_one_name():
    """DECIMAL(38, 18)ToVARCHAR(COALESCE2(avg1, 0)): the name is all before the last
    parenthesis, the arguments inside it."""
    head = (
        "ans1(m)\n"
        'CONSTRUCT [m] [m/RDF(DECIMAL(38, 18)ToVARCHAR(COALESCE2(avg1,"0"^^BIGINT)),'
        "IF_THEN_ELSE(IS_NOT_NULL(avg1),xsd:decimal,xsd:integer))]\n   NATIVE [avg1]"
    )
    sql = "SELECT * FROM (VALUES (CAST(1.5 AS DECIMAL(38, 18))), (NULL)) AS t (avg1)"
    assert [float(v) for (v,) in _rows(head, sql)] == [1.5, 0.0]


def test_a_variable_bound_to_a_constant_or_several_columns_is_not_shown():
    """players_2plus/"0"^^xsd:integer (repeat_buyer_ratio): Ontop proved its value from the
    mapping, and no native column holds it. A value over two columns is no one column's.
    Neither is shown: the path passes the question on (a constant so read matched no
    gold)."""
    constant = (
        'ans1(g, k)\nCONSTRUCT [g, k] [k/"0"^^xsd:integer, g/RDF(g1,xsd:string)]\n   NATIVE [g1]'
    )
    with pytest.raises(Unread, match="k: a constant"):
        projected(constant, "SELECT 'x' AS g1")
    several = (
        "ans1(m)\nCONSTRUCT [m] [m/RDF(BIGINTToVARCHAR(COALESCE2(a,b)),xsd:integer)]\n"
        "   NATIVE [a, b]"
    )
    with pytest.raises(Unread, match="m: its value reads 2 native columns"):
        projected(several, "SELECT 1 AS a, 2 AS b")
    # A value of no column under an RDF term is a constant too.
    typed = 'ans1(k)\nCONSTRUCT [k] [k/RDF("0"^^BIGINT,xsd:integer)]\n   NATIVE [v0]'
    with pytest.raises(Unread, match="reads 0 native columns"):
        projected(typed, "SELECT 1 AS v0")


def test_a_type_chosen_by_a_code_binds_where_the_code_is_one_named():
    """RDF(v0, RDF_TYPE{2=xsd:string}(v3)): a value is bound where its type code is 2."""
    head = (
        "ans1(band, n)\n"
        "CONSTRUCT [band, n] [n/RDF(BIGINTToVARCHAR(v1),xsd:integer), band/RDF(v0,RDF_TYPE"
        "{2=xsd:string}(v3))]\n   NATIVE [v0, v1, v3]"
    )
    sql = "SELECT * FROM (VALUES ('< 50', 3, 2), ('?', 1, 9)) AS t (v0, v1, v3)"
    assert _rows(head, sql) == [("< 50", 3), (None, 1)]


def test_a_variable_with_no_term_is_the_native_column_of_its_name():
    head = "ans1(t, n)\nCONSTRUCT [t, n] [t/RDF(t1,xsd:string)]\n   NATIVE [t1, n]"
    assert parse(head).terms.keys() == {"t"}
    assert _rows(head, "SELECT 'a' AS t1, 4 AS n") == [("a", 4)]


def test_a_head_using_what_is_not_read_here_is_unread():
    """A function this module does not read, two NATIVE nodes, a variable of neither, no
    variable: Unread, and the path passes the question on rather than show the native
    columns by position."""
    unread = [
        "ans1(x)\nCONSTRUCT [x] [x/RDF(SOMEFN(v0),xsd:string)]\n NATIVE [v0]",
        "ans1(x)\nUNION\n NATIVE [a]\n NATIVE [b]",
        "ans1(x)\nCONSTRUCT [x] []\n NATIVE [v0]",
        "ans1()\nCONSTRUCT [] []\n NATIVE [v0]",
        "ans1(x)\nCONSTRUCT x\n NATIVE [v0]",
    ]
    for head in unread:
        with pytest.raises(Unread):
            projected(head, "SELECT 1 AS v0")
