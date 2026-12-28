"""What the Ontop mapping's graph holds, on rows: the rows the rules keep, each once.

The oracle is the W3C reading of the mapping (tests/r2rml.py, rdflib's SPARQL over the
graph it defines), set against SQL written by hand for the same question and against
the compiler's answer: three readings, none of them Ontop's or the code's own.
"""

import json
from datetime import UTC, datetime

import pytest
import sqlglot
from r2rml import materialize
from rdflib import RDF, URIRef
from test_query_semantics import column, join, loaded, run, snapshot, table

from core.knowledge import ontop_rows
from core.knowledge.model import MetricKnowledge
from core.knowledge.ontop import db_metadata
from core.knowledge.ontop_rows import ExpandError, expand, key_columns
from core.knowledge.rdf import column_property, join_property, mapping_graph, table_class
from core.query.join_contract import JoinVerification, signature
from core.query.spec import Measure, QuerySpec

DAY = "2026-07-29"

SALES = table(
    "dw.sales",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("txn_id", "string", "identifier"),
        column("line_id", "string", "identifier"),
        column("guid", "string", "identifier"),
        column("country_cd", "string", "code"),
        column("expt_yn", "string", "code", excludes_rows_when="Y"),
        column("amt", "double", "measure"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": DAY},
    grain_columns=["txn_id", "line_id"],
    key_columns=["base_dt", "txn_id", "line_id"],
    key_verified=True,
)
USERS = table(
    "dw.users",
    [
        column("guid", "string", "identifier"),
        column("test_yn", "string", "code", excludes_rows_when="Y", exclusion_scope="entity"),
    ],
    role="dimension",
    grain_columns=["guid"],
    key_columns=["guid"],
    key_verified=True,
)
COUNTRY = table(
    "meta.country",
    [column("country_cd", "string", "identifier"), column("continent_nm", "string", "attribute")],
    role="dimension",
    grain_columns=["country_cd"],
    key_columns=["country_cd"],
    key_verified=True,
)
GOODS = table(
    "dw.goods_log",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("log_id", "string", "identifier"),
        column("change_type_cd", "string", "code"),
        column("cnt", "bigint", "measure"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": DAY},
    grain_columns=["log_id"],
    key_columns=["base_dt", "log_id"],
    key_verified=False,
)
TO_USER = join("dw.sales", "dw.users", ("guid", "guid")).model_copy(
    update={"coverage": 1.0, "parent_unique": True}
)
TO_COUNTRY = join("dw.sales", "meta.country", ("country_cd", "country_cd")).model_copy(
    update={"coverage": 1.0, "parent_unique": True}
)
REVENUE = MetricKnowledge(
    id="dw.sales.revenue",
    name="revenue",
    label="매출",
    table="dw.sales",
    aggregation="sum",
    target_column="amt",
    time_column="base_dt",
)
SNAPSHOT = snapshot([SALES, USERS, COUNTRY, GOODS], [TO_USER, TO_COUNTRY], [REVENUE])
ROWS = {
    "dw.sales": [
        (DAY, "t1", "1", "u1", "KR", "N", 10.0),
        (DAY, "t1", "2", "u1", "KR", "N", 4.0),
        (DAY, "t2", None, "u2", "JP", "N", 7.0),  # a counted key with a NULL part
        (DAY, "t3", "1", "u1", "US", None, 2.0),  # not marked: not excluded
        (DAY, "t4", "1", "u1", "KR", "Y", 100.0),  # its own rule leaves it out
        (DAY, "t5", "1", "u9", "KR", "N", 50.0),  # a test user's: inherited rule
        ("2026-07-28", "t1", "1", "u1", "KR", "N", 1000.0),
    ],
    "dw.users": [("u1", "N"), ("u2", None), ("u9", "Y")],
    "meta.country": [("KR", "아시아"), ("JP", "아시아"), ("US", "북미")],
    "dw.goods_log": [
        (DAY, "L1", "GET", 5),
        (DAY, "L1", "GET", 5),  # the same log id twice: no key names one row
        (DAY, "L1", "USE", 7),
    ],
}
# The rows no figure counts, by hand: t4 (marked), t5 (its user is a test account).
KEPT_ON_DAY = 10.0 + 4.0 + 7.0 + 2.0


def _p(table_id: str, name: str) -> str:
    return f"<{column_property(SNAPSHOT, table_id, name)}>"


def _sparql(query: str) -> list[tuple]:
    db = loaded(SNAPSHOT, ROWS)
    graph = materialize(db, SNAPSHOT, mapping_graph(SNAPSHOT))
    return [
        tuple(v.toPython() if v is not None else None for v in row) for row in graph.query(query)
    ]


def _duck(sql: str) -> list[tuple]:
    [duck] = sqlglot.transpile(sql, read="trino", write="duckdb")
    return loaded(SNAPSHOT, ROWS).sql(duck).fetchall()


def test_every_row_the_rules_keep_is_one_row_of_its_class_a_null_key_part_too():
    by_hand = _duck(
        f"""SELECT sum(s.amt) FROM dw.sales s JOIN dw.users u ON u.guid = s.guid
        WHERE s.base_dt = '{DAY}' AND (s.expt_yn IS NULL OR s.expt_yn <> 'Y')
        AND (u.test_yn IS NULL OR u.test_yn <> 'Y')"""
    )
    [[through_graph]] = _sparql(
        f'SELECT (SUM(?a) AS ?s) WHERE {{ ?r {_p("dw.sales", "base_dt")} "{DAY}" . '
        f"?r {_p('dw.sales', 'amt')} ?a }}"
    )
    compiled = run(
        SNAPSHOT,
        QuerySpec(answerable=True, measures=[Measure(metric=REVENUE.id, label="매출")]),
        ROWS,
    )
    assert by_hand == [(KEPT_ON_DAY,)]
    assert through_graph == KEPT_ON_DAY
    assert compiled == [(KEPT_ON_DAY,)]


def test_a_count_of_a_class_counts_the_rows_kept_whatever_sparql_leaves_unsaid():
    """No filter on the rule's column, none on the user: the rows are left out already.
    A row whose flag is not set is counted, as `!=` keeps it in the compiler."""
    [[rows]] = _sparql(
        f"SELECT (COUNT(?r) AS ?n) WHERE {{ ?r a <{table_class(SNAPSHOT, 'dw.sales')}> . "
        f'?r {_p("dw.sales", "base_dt")} "{DAY}" }}'
    )
    assert rows == 4


def test_the_rule_is_kept_through_a_join_too():
    continent = _p("meta.country", "continent_nm")
    found = _sparql(
        f'SELECT ?c (SUM(?a) AS ?s) WHERE {{ ?r {_p("dw.sales", "base_dt")} "{DAY}" . '
        f"?r {_p('dw.sales', 'amt')} ?a . "
        f"?r <{join_property(SNAPSHOT, TO_COUNTRY.id)}> ?k . ?k {continent} ?c }} GROUP BY ?c"
    )
    assert sorted(found) == [("북미", 2.0), ("아시아", 21.0)]


def test_a_table_whose_key_was_not_counted_is_not_mapped():
    """Its rows cannot each be named: two alike are one subject, and a sum counts them
    once (5 + 5 read as 5). It is left to the other paths."""
    mapping = mapping_graph(SNAPSHOT)
    classes = set(mapping.objects(None, URIRef("http://www.w3.org/ns/r2rml#class")))
    assert URIRef(table_class(SNAPSHOT, "dw.goods_log")) not in classes
    assert URIRef(table_class(SNAPSHOT, "dw.sales")) in classes
    relations = [r["name"][1] for r in db_metadata(SNAPSHOT)["relations"]]
    assert '"dw__goods_log"' not in relations
    assert not any(mapping.triples((None, RDF.type, URIRef(table_class(SNAPSHOT, "dw.goods_log")))))


def test_ontop_is_told_the_row_key_on_the_views_own_key_columns():
    [sales] = [r for r in db_metadata(SNAPSHOT)["relations"] if r["name"][1] == '"dw__sales"']
    assert sales["name"][0] == '"knoria_rows_v0001"'
    keys = [f'"{name}"' for name, _ in key_columns(SALES)]
    [row] = [u for u in sales["uniqueConstraints"] if u["isPrimaryKey"]]
    assert row["determinants"] == keys
    nullable = {c["name"]: c["isNullable"] for c in sales["columns"]}
    assert all(nullable[k] is False for k in keys)
    assert nullable['"line_id"'] is True


def test_a_foreign_key_is_declared_only_into_a_parent_whose_view_leaves_no_row_out():
    """Ontop drops a join a foreign key says always finds its parent: into a parent
    whose rules leave rows out, a child row of a left-out parent would be counted."""
    relations = {r["name"][1]: r for r in db_metadata(SNAPSHOT)["relations"]}
    targets = {f["to"]["relation"][1] for f in relations['"dw__sales"']["foreignKeys"]}
    assert targets == {'"meta__country"'}


@pytest.mark.parametrize(
    ("scope", "sampled", "has_foreign_key"),
    [("", False, True), ("", True, False), (" WHERE \"base_dt\" = '2026-07-29'", False, False)],
)
def test_foreign_key_coverage_must_cover_the_whole_child_relation(scope, sampled, has_foreign_key):
    known = SNAPSHOT.model_copy(deep=True)
    relationship = next(j for j in known.joins if j.parent_table == COUNTRY.id)
    relationship.verification = JoinVerification(
        project_id=known.project_id,
        source_id=SALES.source_id,
        signature=signature(relationship.pairs, relationship.parent_conditions),
        measured_at=datetime.now(UTC),
        child_scope=scope,
        child_sampled=sampled,
        child_types={"country_cd": "string"},
        parent_types={"country_cd": "string"},
    )
    sales = next(r for r in db_metadata(known)["relations"] if r["name"][1] == '"dw__sales"')
    assert bool(sales["foreignKeys"]) is has_foreign_key


def test_the_views_key_columns_are_named_apart_from_the_tables_own():
    clashing = SALES.model_copy(
        update={"columns": [*SALES.columns, column("knoria_key_0", "string", "attribute")]}
    )
    names = [name for name, _ in key_columns(clashing)]
    assert len(set(names)) == 3
    assert not {n.lower() for n in names} & {c.name.lower() for c in clashing.columns}


# The shape of Ontop 5.5.0's SQL over the mapping (captured from a local endpoint).
ONTOP_SUM = (
    'SELECT SUM(CAST(r1."amt" AS DOUBLE PRECISION)) AS "sum1"\n'
    'FROM "knoria_rows_v0001"."dw__sales" r1\n'
    f'WHERE (r1."amt" IS NOT NULL AND \'{DAY}\' = r1."base_dt")'
)


def test_ontops_sql_expanded_reads_the_rows_the_rules_keep():
    expanded = expand(ONTOP_SUM, SNAPSHOT).sql
    assert _duck(expanded) == [(KEPT_ON_DAY,)]


# A country's day of sales over 3 by users: an OPTIONAL that reads two relations.
_OF = '"knoria_rows_v0001"."{}" {}'.format
_COUNTRY, _SALES, _USERS = (
    _OF("meta__country", "r1"),
    _OF("dw__sales", "r2"),
    _OF("dw__users", "r3"),
)
_OVER_3 = f'(r2."guid" = r3."guid" AND r2."base_dt" = \'{DAY}\' AND r2."amt" > 3)'
_ASIA = _OF("meta__country", "r4")
_ASIA += ' ON (r4."country_cd" = r2."country_cd" AND r4."continent_nm" = \'아시아\')'
_SAME = 'r1."country_cd" = r2."country_cd"'
_HEAD = 'SELECT r1."country_cd" AS "k", COUNT(r2."txn_id") AS "n" FROM'
_KEPT = "(s.expt_yn IS NULL OR s.expt_yn <> 'Y') AND (u.test_yn IS NULL OR u.test_yn <> 'Y')"


@pytest.mark.parametrize(
    "read",
    [
        # As Ontop writes it, in brackets, and with the two relations before the outer join.
        f"{_COUNTRY} LEFT OUTER JOIN {_SALES} JOIN {_USERS} ON {_OVER_3} ON {_SAME}",
        f"{_COUNTRY} LEFT OUTER JOIN ({_SALES} JOIN {_USERS} ON {_OVER_3}) ON {_SAME}",
        f"({_SALES} JOIN {_USERS} ON {_OVER_3}) RIGHT OUTER JOIN {_COUNTRY} ON {_SAME}",
        # Three relations: side by side, and one inside the other.
        f"{_COUNTRY} LEFT OUTER JOIN {_SALES} JOIN {_USERS} ON {_OVER_3} JOIN {_ASIA} ON {_SAME}",
        f"{_COUNTRY} LEFT OUTER JOIN {_USERS} JOIN {_SALES} JOIN {_ASIA} ON {_OVER_3} ON {_SAME}",
    ],
    ids=["as written", "in brackets", "before the outer", "three, side by side", "three, inside"],
)
@pytest.mark.parametrize("inside", [False, True], ids=["at the top", "in a subquery"])
def test_a_join_written_inside_another_keeps_every_condition(read, inside):
    """Its rows by SQL written by hand over the tables, no join inside a join: without the
    inner one the SQL ran on, and counted every sale of the country, of any day and size."""
    sql = f'{_HEAD} {read} GROUP BY r1."country_cd"'
    if inside:
        sql = f'SELECT q."k" AS "k", q."n" AS "n" FROM ({sql}) q'
    by_hand = _duck(
        f"""SELECT c.country_cd, count(d.txn_id) FROM meta.country c LEFT JOIN (
        SELECT s.txn_id, s.country_cd FROM dw.sales s JOIN dw.users u ON u.guid = s.guid
        WHERE s.base_dt = '{DAY}' AND s.amt > 3 AND {_KEPT}) d ON d.country_cd = c.country_cd
        GROUP BY 1"""
    )
    assert sorted(by_hand) == [("JP", 1), ("KR", 2), ("US", 0)]
    assert sorted(_duck(expand(sql, SNAPSHOT).sql)) == sorted(by_hand)


def test_an_sql_that_lost_a_join_or_a_condition_is_no_answer(monkeypatch):
    def without_its_joins(view, relation):
        relation.replace(sqlglot.exp.Subquery(this=view, alias=relation.args["alias"]))

    nested = f"{_HEAD} {_COUNTRY} LEFT OUTER JOIN {_SALES} JOIN {_USERS} ON {_OVER_3} ON {_SAME}"
    nested += ' GROUP BY r1."country_cd"'
    expand(nested, SNAPSHOT)
    monkeypatch.setattr(ontop_rows, "read_instead", without_its_joins)
    expand(ONTOP_SUM, SNAPSHOT)  # nothing of it was on the relation
    with pytest.raises(ExpandError):
        expand(nested, SNAPSHOT)


def test_the_expanded_view_reads_only_the_columns_ontops_sql_reads():
    """What a person's scope is checked against: a column the query does not read is
    not read by its view (the rules' own reads aside)."""
    expanded = sqlglot.parse_one(expand(ONTOP_SUM, SNAPSHOT).sql, dialect="trino")
    view = next(s for s in expanded.find_all(sqlglot.exp.Subquery))
    selected = {e.alias_or_name for e in view.this.expressions}
    assert selected == {"amt", "base_dt"}


def test_sql_of_another_version_or_of_a_relation_not_mapped_is_refused():
    with pytest.raises(ExpandError):
        expand(ONTOP_SUM.replace("v0001", "v0002"), SNAPSHOT)
    with pytest.raises(ExpandError):
        expand(ONTOP_SUM.replace("dw__sales", "dw__goods_log"), SNAPSHOT)
    with pytest.raises(ExpandError):
        expand(ONTOP_SUM.replace('r1."amt"', 'r1."secret"'), SNAPSHOT)


def test_sql_naming_no_relation_of_the_mapping_is_left_as_it_is():
    assert expand("SELECT 1 AS x", SNAPSHOT).sql == "SELECT 1 AS x"


def test_the_mapping_and_the_metadata_name_the_same_relations():
    mapping = mapping_graph(SNAPSHOT).serialize(format="turtle")
    for relation in db_metadata(SNAPSHOT)["relations"]:
        assert ".".join(relation["name"]).replace('"', '\\"') in mapping
    json.dumps(db_metadata(SNAPSHOT))


def test_the_vocabulary_names_the_tables_it_cannot_map_with_their_metrics():
    """A question about an unmapped table is refused and passed on, not answered from
    another table with a metric of the same name: the model is told which they are."""
    from core.query.sparql import system, vocabulary

    counted = MetricKnowledge(
        id="dw.goods_log.get",
        name="get",
        label="획득량",
        table="dw.goods_log",
        aggregation="sum",
        target_column="cnt",
        time_column="base_dt",
    )
    words = vocabulary(SNAPSHOT.model_copy(update={"metrics": [REVENUE, counted]}))
    assert words["unmapped"] == [
        {"table": "dw.goods_log", "label": GOODS.label, "metrics": ["획득량"]}
    ]
    assert "dw.goods_log" not in {t["table"] for t in words["tables"]}
    assert "획득량" not in {m["label"] for m in words["metrics"]}
    assert "`unmapped`" in system()
    # Everything mapped: nothing said.
    assert "unmapped" not in vocabulary(SNAPSHOT.model_copy(update={"tables": [SALES, USERS]}))


THEIRS = MetricKnowledge(
    id="dw.goods_log.get",
    name="get",
    label="획득량",
    table="dw.goods_log",
    aggregation="sum",
    target_column="cnt",
    time_column="base_dt",
)
THEIR_COUNT = THEIRS.model_copy(
    update={"id": "dw.goods_log.n", "label": "건수", "aggregation": "count", "target_column": None}
)
OURS = REVENUE.model_copy(update={"id": "dw.sales.get", "label": "획득량"})
OUR_COUNT = REVENUE.model_copy(
    update={"id": "dw.sales.n", "label": "건수", "aggregation": "count", "target_column": None}
)
SHARED = SNAPSHOT.model_copy(update={"metrics": [OURS, OUR_COUNT, THEIRS, THEIR_COUNT]})
AMT, DT = _p("dw.sales", "amt"), _p("dw.sales", "base_dt")
SALES_CLASS = f"<{table_class(SNAPSHOT, 'dw.sales')}>"
PREFIX = str(column_property(SNAPSHOT, "dw.sales", "amt")).rsplit("/", 1)[0] + "/"


@pytest.mark.parametrize(
    ("sparql", "found"),
    [
        (f"SELECT (SUM(?a) AS ?s) WHERE {{ ?r {AMT} ?a }}", ["획득량"]),
        # A prefixed name, however the prompt says to write IRIs.
        (f"PREFIX c: <{PREFIX}> SELECT (SUM(?a) AS ?s) WHERE {{ ?r c:amt ?a }}", ["획득량"]),
        # ; and , lists.
        (f'SELECT (SUM(?a) AS ?s) WHERE {{ ?r {DT} "{DAY}" ; {AMT} ?a , ?b }}', ["획득량"]),
        # And inside NOT EXISTS, where the parser keeps each list as one run of terms.
        (
            f"SELECT (SUM(?a) AS ?s) WHERE {{ ?r {AMT} ?a "
            f'FILTER NOT EXISTS {{ ?r {DT} "{DAY}" ; {AMT} ?b , ?c }} }}',
            ["획득량"],
        ),
        ("SELECT (SUM(xsd:decimal(?a)) AS ?s) WHERE { ?r " + AMT + " ?a }", ["획득량"]),
        # An expression over the figure: it is still what is summed.
        (f"SELECT (SUM(?a * 2) AS ?s) WHERE {{ ?r {AMT} ?a }}", ["획득량"]),
        (f"SELECT (SUM(IF(?a > 0, ?a, 0)) AS ?s) WHERE {{ ?r {AMT} ?a }}", ["획득량"]),
        (f"SELECT (SUM(?c) AS ?s) WHERE {{ ?r {AMT} ?a BIND(?a + 1 AS ?c) }}", ["획득량"]),
        # A count of rows: of the class, or of every row read.
        (f"SELECT (COUNT(?r) AS ?n) WHERE {{ ?r a {SALES_CLASS} }}", ["건수"]),
        (f'SELECT (COUNT(*) AS ?n) WHERE {{ ?r {DT} "{DAY}" }}', ["건수"]),
        # Not computed: another aggregate of the figure, or the namesake's column only
        # filtered on.
        (f"SELECT (MAX(?a) AS ?s) WHERE {{ ?r {AMT} ?a }}", []),
        (f"SELECT ?d WHERE {{ ?r {AMT} ?a ; {DT} ?d FILTER(?a > 0) }}", []),
    ],
)
def test_sparql_computing_a_figure_whose_namesake_is_unmapped_is_found(sparql, found):
    """What the model wrote, read from its algebra: the figure it computes has a namesake
    on an unmapped table, so the question may mean that one."""
    from core.query.sparql import unmapped_namesakes

    assert unmapped_namesakes(SHARED, sparql) == found
    # No namesake: nothing, whatever it computes.
    assert unmapped_namesakes(SNAPSHOT, sparql) == []


def test_a_synonym_alone_is_no_namesake_and_unreadable_sparql_fails_closed():
    from core.query.sparql import Unreadable, unmapped_namesakes

    alias = OURS.model_copy(update={"label": "매출", "synonyms": ["획득량"]})
    aliased = SHARED.model_copy(update={"metrics": [alias, THEIRS]})
    assert unmapped_namesakes(aliased, f"SELECT (SUM(?a) AS ?s) WHERE {{ ?r {AMT} ?a }}") == []
    with pytest.raises(Unreadable):
        unmapped_namesakes(SHARED, "SELECT (SUM(?a) AS ?s) WHERE { ?r ")
    with pytest.raises(Unreadable):
        unmapped_namesakes(SHARED, f"SELECT (SUM(?a) AS ?s) WHERE {{ ?r {AMT}/{AMT} ?a }}")
    with pytest.raises(Unreadable):
        unmapped_namesakes(SHARED, "SELECT (SUM(?v) AS ?s) WHERE { ?r ?p ?v }")
    # A path second in a NOT EXISTS's ; list, read there as it is alone.
    with pytest.raises(Unreadable):
        unmapped_namesakes(
            SHARED,
            f"SELECT (SUM(?a) AS ?s) WHERE {{ ?r {AMT} ?a "
            f"FILTER NOT EXISTS {{ ?r {DT} ?d ; {AMT}/{AMT} ?b }} }}",
        )


def test_sparql_is_parsed_one_at_a_time_across_threads():
    """In a fresh process, rdflib parsing in threads fails nearly every query."""
    import subprocess
    import sys

    script = (
        "from concurrent.futures import ThreadPoolExecutor\n"
        "from core.query.sparql import parse\n"
        "q = 'SELECT ?g (SUM(?a) AS ?s) WHERE { ?r <urn:x:a> ?a . ?r <urn:x:g> ?g "
        'FILTER(SUBSTR(?g, 1, 7) = "2026-07") } GROUP BY ?g ORDER BY DESC(?s)\'\n'
        "def one(_):\n"
        "    try:\n"
        "        parse(q)\n"
        "        return 0\n"
        "    except Exception:\n"
        "        return 1\n"
        "with ThreadPoolExecutor(6) as ex:\n"
        "    print(sum(ex.map(one, range(60))))\n"
    )
    ran = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)
    assert ran.stdout.strip() == "0"
