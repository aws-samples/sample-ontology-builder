"""A code dictionary whose rows no counted key names (its stated grain repeats) is not a
class of the mapping, but a join that measured its key unique where it reads it (one code
group, one day) reaches it: a name for a code. Such a row stands for the rows joined to
it, so what the join reads is grouped and filtered by, never counted or added up."""

import sqlglot
from r2rml import materialize
from test_query_semantics import column, join, loaded, run, snapshot, table

from core.knowledge.model import MetricKnowledge
from core.knowledge.ontop import db_metadata
from core.knowledge.ontop_rows import expand, relation_schema, via_joins, via_relation_name
from core.knowledge.rdf import column_property, join_property, mapping_graph, table_class
from core.query.sparql import aggregates_through_unmapped, vocabulary
from core.query.spec import Dimension, Measure, QuerySpec

CODES = table(
    "meta.codes",
    [
        column("grp_cd", "string", "code"),
        column("cd", "string", "identifier"),
        column("nm", "string", "attribute"),
    ],
    role="dictionary",
    grain_columns=["grp_cd", "cd"],
    key_columns=["grp_cd", "cd"],
    key_verified=False,  # counted: group Z repeats its code
)
SALES = table(
    "dw.sales",
    [
        column("txn_id", "string", "identifier"),
        column("market_cd", "string", "code"),
        column("amt", "double", "measure"),
    ],
    grain_columns=["txn_id"],
    key_columns=["txn_id"],
    key_verified=True,
)
MARKET = join("dw.sales", "meta.codes", ("market_cd", "cd")).model_copy(
    update={"parent_conditions": [("grp_cd", "G1")], "parent_unique": True, "coverage": 1.0}
)
AMOUNT = MetricKnowledge(
    id="dw.sales.amt",
    name="amt",
    label="매출",
    table="dw.sales",
    aggregation="sum",
    target_column="amt",
    time_column=None,
)
SNAPSHOT = snapshot([CODES, SALES], [MARKET], [AMOUNT])
ROWS = {
    "meta.codes": [
        ("G1", "A", "Alpha"),
        ("G1", "B", "Beta"),
        ("G2", "A", "Apple"),  # the same code in another group
        ("GZ", "Z", "z1"),
        ("GZ", "Z", "z2"),  # a repeated grain: why the table has no counted key
    ],
    "dw.sales": [("t1", "A", 10.0), ("t2", "A", 5.0), ("t3", "B", 1.0), ("t4", "Q", 7.0)],
}
NAME = f"<{column_property(SNAPSHOT, 'meta.codes', 'nm')}>"
TO_MARKET = f"<{join_property(SNAPSHOT, MARKET.id)}>"
AMT = f"<{column_property(SNAPSHOT, 'dw.sales', 'amt')}>"
BY_NAME = (
    f"SELECT ?n (SUM(?a) AS ?s) WHERE {{ ?r {AMT} ?a . ?r {TO_MARKET} ?m . ?m {NAME} ?n }} "
    "GROUP BY ?n"
)


def test_a_breakdown_by_a_name_through_the_join_agrees_with_the_compiler_and_by_hand():
    graph = materialize(loaded(SNAPSHOT, ROWS), SNAPSHOT, mapping_graph(SNAPSHOT))
    through_graph = sorted(tuple(v.toPython() for v in r) for r in graph.query(BY_NAME))
    [duck] = sqlglot.transpile(
        """SELECT c.nm, sum(s.amt) FROM dw.sales s JOIN meta.codes c
        ON c.cd = s.market_cd AND c.grp_cd = 'G1' GROUP BY 1""",
        read="trino",
        write="duckdb",
    )
    by_hand = sorted(loaded(SNAPSHOT, ROWS).sql(duck).fetchall())
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=AMOUNT.id, label="매출")],
        dimensions=[Dimension(table="meta.codes", column="nm", label="이름")],
    )
    compiled = sorted((n, v) for n, v in run(SNAPSHOT, spec, ROWS) if n is not None)
    # Apple (the same code in another group) never meets a sale.
    assert by_hand == [("Alpha", 15.0), ("Beta", 1.0)]
    assert through_graph == by_hand
    assert compiled == by_hand


def test_the_dictionary_is_no_class_its_rows_are_not_counted():
    mapping = mapping_graph(SNAPSHOT).serialize(format="turtle")
    assert str(table_class(SNAPSHOT, "meta.codes")) not in mapping
    assert via_relation_name(MARKET) in mapping


def test_an_aggregate_of_what_the_join_reaches_is_refused_grouping_by_it_is_not():
    count = f"SELECT (COUNT(DISTINCT ?m) AS ?n) WHERE {{ ?r {TO_MARKET} ?m }}"
    names = f"SELECT (COUNT(DISTINCT ?n) AS ?k) WHERE {{ ?r {TO_MARKET} ?m . ?m {NAME} ?n }}"
    assert aggregates_through_unmapped(SNAPSHOT, count) == ["meta.codes"]
    assert aggregates_through_unmapped(SNAPSHOT, names) == ["meta.codes"]
    assert aggregates_through_unmapped(SNAPSHOT, BY_NAME) == []


def test_a_not_exists_list_is_read_as_its_triples_written_one_per_line():
    """rdflib keeps a FILTER (NOT) EXISTS's pattern as parsed: one subject's `;` list is one
    run of its terms (s p1 o1 s p2 o2), read as its triples."""
    lines = (
        f"SELECT (COUNT(DISTINCT ?m) AS ?n) WHERE {{ ?r {TO_MARKET} ?m "
        f"FILTER NOT EXISTS {{ ?r {AMT} ?a . ?r {TO_MARKET} ?m }} }}"
    )
    listed = lines.replace(" . ?r ", " ; ")
    assert aggregates_through_unmapped(SNAPSHOT, listed) == ["meta.codes"]
    assert aggregates_through_unmapped(SNAPSHOT, lines) == ["meta.codes"]


def test_ontops_sql_through_the_join_expands_to_its_group_alone():
    rel = f'"{relation_schema(SNAPSHOT)}"'
    sql = (
        f'SELECT r2."nm" AS "n", SUM(r1."amt") AS "s" FROM {rel}."dw__sales" r1, '
        f'{rel}."{via_relation_name(MARKET)}" r2 WHERE r1."market_cd" = r2."cd" GROUP BY r2."nm"'
    )
    [duck] = sqlglot.transpile(expand(sql, SNAPSHOT).sql, read="trino", write="duckdb")
    assert sorted(loaded(SNAPSHOT, ROWS).sql(duck).fetchall()) == [("Alpha", 15.0), ("Beta", 1.0)]


def test_a_join_written_inside_the_join_to_the_dictionary_is_kept():
    """Of each sale, the sales over 3 of its market by the group's codes: the join of the
    two stands on the dictionary's side of the outer join, and its condition with it."""
    of = f'"{relation_schema(SNAPSHOT)}"."{{}}" {{}}'.format
    sales, codes, others = (
        of("dw__sales", "r1"),
        of(via_relation_name(MARKET), "r2"),
        of("dw__sales", "r3"),
    )
    sql = (
        f'SELECT r1."txn_id" AS "t", COUNT(r2."cd") AS "n" FROM {sales} LEFT OUTER JOIN {codes} '
        f'JOIN {others} ON (r3."market_cd" = r2."cd" AND r3."amt" > 3) '
        f'ON r1."market_cd" = r2."cd" GROUP BY r1."txn_id"'
    )
    by_hand = """SELECT s.txn_id, count(d.cd) FROM dw.sales s LEFT JOIN (
        SELECT c.cd FROM meta.codes c JOIN dw.sales o ON o.market_cd = c.cd
        WHERE c.grp_cd = 'G1' AND o.amt > 3) d ON d.cd = s.market_cd GROUP BY 1"""
    read, hand = (
        sorted(loaded(SNAPSHOT, ROWS).sql(duck).fetchall())
        for text in (expand(sql, SNAPSHOT).sql, by_hand)
        for duck in sqlglot.transpile(text, read="trino", write="duckdb")
    )
    assert hand == [("t1", 2), ("t2", 2), ("t3", 0), ("t4", 0)]
    assert read == hand


def test_ontop_is_told_the_joins_key_on_the_relation_and_the_model_what_it_reads():
    relations = {r["name"][1]: r for r in db_metadata(SNAPSHOT)["relations"]}
    via = relations[f'"{via_relation_name(MARKET)}"']
    assert via["uniqueConstraints"][0]["determinants"] == ['"cd"']
    assert '"meta__codes"' not in relations
    words = vocabulary(SNAPSHOT)
    [sales] = [t for t in words["tables"] if t["table"] == "dw.sales"]
    [to] = sales["joins"]
    assert to["property"] == str(join_property(SNAPSHOT, MARKET.id))
    assert NAME.strip("<>") in {c["property"] for c in to["reads"]}
    assert [u["table"] for u in words["unmapped"]] == ["meta.codes"]
    assert via_joins(SNAPSHOT) == [MARKET]


def test_a_dated_dictionary_is_read_on_the_rows_own_day_or_its_newest():
    """Aligned by date, a sale reads the name its own day gave the code; not aligned, the
    name of the dictionary's newest day."""
    days = table(
        "meta.day_codes",
        [
            column("base_dt", "string", "time", partition_key=True),
            column("cd", "string", "identifier"),
            column("nm", "string", "attribute"),
        ],
        role="dictionary",
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-07-29"},
        key_verified=False,
    )
    daily = table(
        "dw.daily_sales",
        [
            column("base_dt", "string", "time", partition_key=True),
            column("txn_id", "string", "identifier"),
            column("cd", "string", "code"),
            column("amt", "double", "measure"),
        ],
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-07-29"},
        key_columns=["base_dt", "txn_id"],
        key_verified=True,
    )
    aligned = join("dw.daily_sales", "meta.day_codes", ("cd", "cd")).model_copy(
        update={"aligned_on": ("base_dt", "base_dt"), "parent_unique": True}
    )
    newest = join("dw.sales", "meta.day_codes", ("market_cd", "cd")).model_copy(
        update={"parent_unique": True}
    )
    known = snapshot([days, daily, SALES], [aligned, newest])
    rows = {
        "meta.day_codes": [("2026-07-28", "A", "old"), ("2026-07-29", "A", "new")],
        "dw.daily_sales": [("2026-07-28", "s1", "A", 1.0), ("2026-07-29", "s2", "A", 10.0)],
        "dw.sales": [("t1", "A", 5.0)],
    }
    graph = materialize(loaded(known, rows), known, mapping_graph(known))
    nm = f"<{column_property(known, 'meta.day_codes', 'nm')}>"

    def by_name(child: str, via) -> list:
        amt = f"<{column_property(known, child, 'amt')}>"
        query = (
            f"SELECT ?n (SUM(?a) AS ?s) WHERE {{ ?r {amt} ?a . "
            f"?r <{join_property(known, via.id)}> ?m . ?m {nm} ?n }} GROUP BY ?n"
        )
        return sorted(tuple(v.toPython() for v in r) for r in graph.query(query))

    assert by_name("dw.daily_sales", aligned) == [("new", 10.0), ("old", 1.0)]
    assert by_name("dw.sales", newest) == [("new", 5.0)]
