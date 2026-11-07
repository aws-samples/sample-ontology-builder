"""Ordinary Ontop answers are ordered in SQL, before any result cap."""

import sys
from pathlib import Path

import duckdb
import pytest
import sqlglot

sys.path.insert(0, str(Path(__file__).parent))
from trino_duckdb import to_duckdb

from core.knowledge.model import KnowledgeSnapshot
from core.query.ontop_head import projected
from core.query.ontop_order import analyze_projection, checked_ordinary_keys, default_order
from core.query.row_cap import at_most

SNAPSHOT = KnowledgeSnapshot(
    project_id="order",
    version=1,
    created_at="2026-11-06T00:00:00Z",
    analysis_runs=[],
    tables=[],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[],
)
SPARQL = "SELECT ?g (SUM(?v) AS ?total) WHERE { ?r <urn:g> ?g; <urn:v> ?v } GROUP BY ?g"
HEAD = (
    "ans1(g, total)\n"
    "CONSTRUCT [g, total] [g/RDF(k,xsd:integer), "
    "total/RDF(DECIMALToVARCHAR(s),xsd:decimal)]\nNATIVE [k, s]"
)


def ordered(native, *, sparql=SPARQL, head=HEAD):
    query = projected(head, native)
    return default_order(query, keys_for(sparql, head, query))


def keys_for(sparql, head, query):
    return checked_ordinary_keys(query, analyze_projection(sparql, head, SNAPSHOT), SNAPSHOT)


def rows(query, cap=1001):
    sql = at_most(query.sql("trino"), cap)
    with duckdb.connect() as db:
        return db.execute(to_duckdb(sql)).fetchall()


def test_largest_groups_after_the_unsorted_cap_are_returned_first():
    native = "SELECT i AS k, SUM(i) AS s FROM range(1505) AS t(i) GROUP BY i"
    query = ordered(native)
    got = rows(query)
    assert got == [(i, i) for i in range(1504, 503, -1)]
    capped = sqlglot.parse_one(at_most(query.sql("trino"), 1001), dialect="trino")
    assert capped.args["order"] is not None
    assert capped.args["limit"].expression.this == "1001"
    assert "LIMIT" not in query.args["from_"].this.this.sql("trino")


def test_top_level_native_slice_moves_after_default_order_and_not_after_fetch():
    native = "SELECT i AS k, SUM(i) AS s FROM range(1505) AS t(i) GROUP BY i LIMIT 3 OFFSET 1"
    query = ordered(native)
    assert rows(query) == [(1503, 1503), (1502, 1502), (1501, 1501)]
    inner = query.args["from_"].this.this
    assert inner.args.get("limit") is None and inner.args.get("offset") is None
    assert query.args["limit"].expression.this == "3"
    assert query.args["offset"].expression.this == "1"


def test_every_group_key_breaks_ties_and_second_measure_does_not():
    sparql = (
        "SELECT ?g ?h (SUM(?v) AS ?total) (MAX(?x) AS ?other) "
        "WHERE { ?r <urn:g> ?g; <urn:h> ?h; <urn:v> ?v; <urn:x> ?x } GROUP BY ?g ?h"
    )
    head = (
        "ans1(g, h, total, other)\n"
        "CONSTRUCT [g, h, total, other] [g/RDF(k,xsd:integer), h/RDF(h,xsd:string), "
        "total/RDF(s,xsd:decimal), other/RDF(o,xsd:integer)]\nNATIVE [k, h, s, o]"
    )
    native = (
        "SELECT k, h, SUM(v) AS s, MAX(x) AS o FROM "
        "(VALUES (2,'a',10,99),(1,'z',10,100),(1,'a',10,0),"
        "(NULL,'a',10,999),(0,'a',NULL,5)) AS t(k,h,v,x) GROUP BY k,h"
    )
    assert rows(ordered(native, sparql=sparql, head=head)) == [
        (1, "a", 10, 0),
        (1, "z", 10, 100),
        (2, "a", 10, 99),
        (None, "a", 10, 999),
        (0, "a", None, 5),
    ]


def test_order_uses_the_projected_null_and_numeric_value():
    head = (
        "ans1(g, total)\nCONSTRUCT [g, total] [g/RDF(k,xsd:integer), "
        "total/RDF(DECIMALToVARCHAR(s),IF_ELSE_NULL(IS_NOT_NULL(ok),xsd:decimal))]"
        "\nNATIVE [k, s, ok]"
    )
    native = "SELECT * FROM (VALUES (1,99,NULL),(2,10,1),(3,2,1)) AS t(k,s,ok)"
    assert rows(ordered(native, head=head)) == [(2, 10), (3, 2), (1, None)]


def test_explicit_order_and_its_native_limit_remain_the_translators():
    native = (
        "SELECT i AS k, SUM(i) AS s FROM range(1505) AS t(i) GROUP BY i "
        "ORDER BY s ASC NULLS FIRST LIMIT 3 OFFSET 1"
    )
    before = projected(HEAD, native)
    after = default_order(before, keys_for(SPARQL, HEAD, before))
    assert after is before
    assert rows(after) == [(1, 1), (2, 2), (3, 3)]
    assert after.args["from_"].this.this.args["limit"] is not None


def test_nested_sql_slice_is_not_removed_or_moved():
    native = (
        "SELECT i AS k, SUM(i) AS s FROM "
        "(SELECT i FROM range(1505) AS t(i) ORDER BY i ASC LIMIT 5) AS selected "
        "GROUP BY i LIMIT 2"
    )
    query = ordered(native)
    assert rows(query) == [(4, 4), (3, 3)]
    assert query.sql("trino").count("LIMIT") == 2


def test_plain_numeric_list_output_keeps_its_ascending_order():
    sparql = "SELECT ?g WHERE { ?r <urn:g> ?g }"
    head = "ans1(g)\nCONSTRUCT [g] [g/RDF(k,xsd:integer)]\nNATIVE [k]"
    native = "SELECT * FROM (VALUES (3),(1),(2)) AS t(k)"
    assert rows(ordered(native, sparql=sparql, head=head)) == [(1,), (2,), (3,)]


@pytest.mark.parametrize(
    "sparql,head",
    [
        ("SELECT (SUM(?v) AS ?total) WHERE { ?r <urn:v> ?v }", HEAD),
        (SPARQL + " ORDER BY ASC(?total)", HEAD),
        (
            "SELECT ?g (SUM(?v) AS ?total) WHERE { ?r <urn:v> ?v . "
            "BIND(FLOOR(?v) AS ?g) } GROUP BY ?g",
            HEAD,
        ),
        (
            "SELECT ?g (SUM(?v) AS ?total) WHERE { "
            "{ SELECT ?g ?v WHERE { ?r <urn:g> ?g; <urn:v> ?v } LIMIT 5 } } GROUP BY ?g",
            HEAD,
        ),
        (SPARQL, HEAD.replace("g/RDF(k,xsd:integer)", "g/RDF(k,xsd:date)")),
        (SPARQL, HEAD.replace("g/RDF(k,xsd:integer)", "g/RDF(k,unknown:type)")),
        (
            SPARQL,
            HEAD.replace(
                "g/RDF(k,xsd:integer)",
                "g/RDF(k,IF_THEN_ELSE(IS_NOT_NULL(s),xsd:integer,unknown:type))",
            ),
        ),
    ],
)
def test_unknown_or_special_ordering_is_not_guessed(sparql, head):
    before = projected(head, "SELECT 1 AS k, 2 AS s")
    assert default_order(before, keys_for(sparql, head, before)) is before


def test_set_operation_native_sql_is_not_guessed():
    native = "SELECT 1 AS k, 2 AS s UNION ALL SELECT 2 AS k, 3 AS s"
    before = projected(HEAD, native)
    assert default_order(before, keys_for(SPARQL, HEAD, before)) is before
