"""A column the SPARQL reads where nothing requires a value is read under OPTIONAL: a row
whose column is empty is kept, as the SQL over the table keeps it. Read against the W3C
reading of the mapping (tests/r2rml.py) and SQL written by hand: as written, the
pattern leaves the row out; rewritten, it gives the SQL's rows. What requires the value
(a FILTER term failing without it, a GROUP BY or ORDER BY, an aggregate, a join, the
row's key), or a shape not read, is left as written."""

import pytest
import sqlglot
from r2rml import materialize
from test_ontop_joins import SNAPSHOT as DATED
from test_ontop_joins import _p as dated
from test_query_semantics import column, join, loaded, snapshot, table

from core.knowledge.rdf import column_property, join_property, mapping_graph, table_class
from core.query.sparql import asked_periods, parse
from core.query.unrequired_properties import made_optional, unrequired

CASES = table(
    "w.cases",
    [
        column("case_id", "string", "identifier"),
        column("state", "string", "code"),
        column("score", "double", "measure"),
        column("note", "string", "other"),
        column("site_id", "string", "identifier"),
    ],
    grain_columns=["case_id"],
    key_columns=["case_id"],
    key_verified=True,
)
SITES = table(
    "w.sites",
    [column("site_id", "string", "identifier"), column("region", "string", "code")],
    grain_columns=["site_id"],
    key_columns=["site_id"],
    key_verified=True,
)
AT = join("w.cases", "w.sites", ("site_id", "site_id"))
SNAPSHOT = snapshot([CASES, SITES], [AT])
ROWS = {
    "w.cases": [
        ("c1", "open", 5.0, "first", "s1"),
        ("c2", "closed", 3.0, None, "s1"),
        ("c3", None, 2.0, "third", "s2"),
        ("c4", "closed", 9.0, None, "s2"),
        ("c5", None, None, None, "s1"),
    ],
    "w.sites": [("s1", "east"), ("s2", "west")],
}


def _c(name: str) -> str:
    return f"<{column_property(SNAPSHOT, 'w.cases', name)}>"


ID, STATE, SCORE, NOTE = _c("case_id"), _c("state"), _c("score"), _c("note")
REGION = f"<{column_property(SNAPSHOT, 'w.sites', 'region')}>"
SITE = f"<{join_property(SNAPSHOT, AT.id)}>"
CASE = f"<{table_class(SNAPSHOT, 'w.cases')}>"


def _graph(sparql: str) -> list[tuple]:
    graph = materialize(loaded(SNAPSHOT, ROWS), SNAPSHOT, mapping_graph(SNAPSHOT))
    found = [tuple(v.toPython() if v is not None else None for v in r) for r in graph.query(sparql)]
    return sorted(found, key=repr)


def _sql(sql: str) -> list[tuple]:
    [duck] = sqlglot.transpile(sql, read="trino", write="duckdb")
    return sorted(loaded(SNAPSHOT, ROWS).sql(duck).fetchall(), key=repr)


def test_a_column_only_shown_keeps_the_rows_without_it():
    sparql = f"SELECT ?id ?note WHERE {{ ?c {ID} ?id ; {NOTE} ?note . }}"
    rewritten = made_optional(SNAPSHOT, sparql)
    assert f"OPTIONAL {{ ?c {NOTE} ?note }}" in rewritten
    by_hand = _sql("SELECT case_id, note FROM w.cases")
    assert len(by_hand) == 5
    assert len(_graph(sparql)) == 2  # as written: the rows with a note alone
    assert _graph(rewritten) == by_hand


def test_a_condition_or_another_keeps_the_row_the_other_holds_for():
    sparql = (
        f"SELECT ?id WHERE {{ ?c a {CASE} ; {ID} ?id ; {STATE} ?st ; {SCORE} ?sc . "
        f'FILTER(?st = "open" || ?sc < 4) }}'
    )
    rewritten = made_optional(SNAPSHOT, sparql)
    by_hand = _sql("SELECT case_id FROM w.cases WHERE state = 'open' OR score < 4")
    assert by_hand == [("c1",), ("c2",), ("c3",)]
    assert _graph(sparql) == [("c1",), ("c2",)]
    assert _graph(rewritten) == by_hand


def test_a_count_by_a_parent_s_value_counts_the_rows_either_condition_keeps():
    sparql = (
        f"SELECT ?r (COUNT(?c) AS ?n) WHERE {{ ?c {SITE} ?s ; {STATE} ?st ; {SCORE} ?sc . "
        f'?s {REGION} ?r FILTER(?st = "open" || ?sc < 4) }} GROUP BY ?r'
    )
    rewritten = made_optional(SNAPSHOT, sparql)
    by_hand = _sql(
        "SELECT s.region, COUNT(*) FROM w.cases c JOIN w.sites s ON s.site_id = c.site_id "
        "WHERE c.state = 'open' OR c.score < 4 GROUP BY 1"
    )
    assert by_hand == [("east", 2), ("west", 1)]
    assert _graph(rewritten) == by_hand
    assert _graph(sparql) == [("east", 2)]


def test_a_not_exists_list_is_read_and_the_rewrite_kept_as_with_its_triples_one_per_line():
    """rdflib keeps a FILTER (NOT) EXISTS's pattern as parsed: one subject's `;` list is one
    run of its terms. Read as its triples, the rewrite's days are asked and it is kept, as
    with the triples one per line; read as one triple, the asking raised and the SPARQL
    was kept as written, the case without a note left out."""
    lines = (
        f"SELECT ?id ?note WHERE {{ ?c {ID} ?id ; {NOTE} ?note . "
        f"FILTER NOT EXISTS {{ ?c {STATE} ?st . ?c {SCORE} ?sc }} }}"
    )
    listed = lines.replace(f"?st . ?c {SCORE}", f"?st ; {SCORE}")
    rewritten = made_optional(SNAPSHOT, listed)
    assert f"OPTIONAL {{ ?c {NOTE} ?note }}" in rewritten
    assert rewritten == made_optional(SNAPSHOT, lines).replace(
        f"?st . ?c {SCORE}", f"?st ; {SCORE}"
    )
    by_hand = _sql("SELECT case_id, note FROM w.cases WHERE state IS NULL OR score IS NULL")
    assert by_hand == [("c3", "third"), ("c5", None)]
    assert _graph(listed) == [("c3", "third")]
    assert _graph(rewritten) == by_hand


def test_a_value_made_of_a_column_and_only_shown_is_empty_where_the_column_is():
    sparql = f"SELECT ?id ?b WHERE {{ ?c {ID} ?id ; {SCORE} ?sc . BIND(?sc * 2 AS ?b) }}"
    rewritten = made_optional(SNAPSHOT, sparql)
    assert _graph(rewritten) == _sql("SELECT case_id, score * 2 FROM w.cases")
    # COALESCE, IF's branches and BOUND pass an unbound value too.
    for passing in ("COALESCE(?sc, 0) > 4", "IF(?id = 'c5', true, ?sc > 4)", "!BOUND(?sc)"):
        written = f"SELECT ?id WHERE {{ ?c {ID} ?id ; {SCORE} ?sc . FILTER({passing}) }}"
        assert unrequired(SNAPSHOT, written), passing


@pytest.mark.parametrize(
    "sparql",
    [
        # A FILTER term that fails without it: moving it would change nothing.
        f'SELECT ?id ?st WHERE {{ ?c {ID} ?id ; {STATE} ?st . FILTER(?st = "open") }}',
        f"SELECT ?id WHERE {{ ?c {ID} ?id ; {SCORE} ?sc . FILTER(!(?sc < 4)) }}",
        f"SELECT ?id WHERE {{ ?c {ID} ?id ; {SCORE} ?sc . BIND(?sc * 2 AS ?b) FILTER(?b > 1) }}",
        f"SELECT ?id WHERE {{ ?c {ID} ?id ; {SCORE} ?sc . FILTER(?sc IN (1, 2)) }}",
        # Ordered, grouped or aggregated by it.
        f"SELECT ?id ?sc WHERE {{ ?c {ID} ?id ; {SCORE} ?sc }} ORDER BY DESC(?sc) LIMIT 2",
        f"SELECT ?st (COUNT(?c) AS ?n) WHERE {{ ?c {ID} ?id ; {STATE} ?st }} GROUP BY ?st",
        f"SELECT (SUM(?sc) AS ?t) (COUNT(?c) AS ?n) WHERE {{ ?c {ID} ?id ; {SCORE} ?sc }}",
        # Read by another triple too (a join on it), or by a NOT EXISTS.
        f"SELECT ?id ?st WHERE {{ ?c {ID} ?id ; {STATE} ?st . ?d {STATE} ?st }}",
        f"SELECT ?id ?n WHERE {{ ?c {ID} ?id ; {NOTE} ?n FILTER NOT EXISTS {{ ?d {NOTE} ?n }} }}",
        # The row's key, never empty; a value nothing reads; a row read by it alone.
        f"SELECT ?id WHERE {{ ?c a {CASE} ; {ID} ?id }}",
        f"SELECT ?id WHERE {{ ?c {ID} ?id ; {NOTE} ?n }}",
        f"SELECT ?n WHERE {{ ?c {NOTE} ?n }}",
        # Shapes not read: the writer's OPTIONAL, a UNION, a subquery, a BIND between blocks.
        f"SELECT ?id ?n WHERE {{ ?c {ID} ?id OPTIONAL {{ ?c {STATE} ?s }} ?c {NOTE} ?n }}",
        f"SELECT ?id ?n WHERE {{ {{ ?c {ID} ?id ; {NOTE} ?n }} UNION {{ ?c {ID} ?id }} }}",
        f"SELECT ?id ?n WHERE {{ ?c {NOTE} ?n {{ SELECT ?c ?id WHERE {{ ?c {ID} ?id }} }} }}",
        f"SELECT ?id ?n WHERE {{ ?c {ID} ?id . BIND(1 AS ?x) ?c {NOTE} ?n }}",
        "SELECT ?id WHERE { ?c <urn:x:not-mapped> ?id }",
        "not SPARQL",
    ],
)
def test_what_requires_the_value_or_is_not_read_is_left_as_written(sparql):
    assert made_optional(SNAPSHOT, sparql) == sparql


def test_the_rewrite_keeps_how_the_pattern_is_written_and_reads_as_the_written_one():
    sparql = (
        f'SELECT ?id ?note ?b WHERE {{\n  FILTER(?id != "c9")\n  ?c a {CASE} ;\n'
        f"     {ID} ?id ;\n     {NOTE} ?note ;\n     {SCORE} ?sc .\n"
        "  # the score, doubled\n  BIND(?sc * 2 AS ?b)\n} ORDER BY ?id"
    )
    rewritten = made_optional(SNAPSHOT, sparql)
    assert rewritten.startswith('SELECT ?id ?note ?b WHERE {\n  FILTER(?id != "c9")\n')
    assert rewritten.endswith("# the score, doubled\n  BIND(?sc * 2 AS ?b)\n} ORDER BY ?id")
    # In the order written, each in its own OPTIONAL, before the BIND that reads one.
    assert f"OPTIONAL {{ ?c {NOTE} ?note }} OPTIONAL {{ ?c {SCORE} ?sc }}" in rewritten
    parse(rewritten)
    assert _graph(rewritten) == _sql(
        "SELECT case_id, note, score * 2 FROM w.cases WHERE case_id != 'c9'"
    )
    assert len(_graph(sparql)) == 2


def test_a_dated_table_is_asked_the_same_days_with_a_column_under_optional():
    amt, day, txn = (
        dated("dw.sales", "amt"),
        dated("dw.sales", "base_dt"),
        dated("dw.sales", "txn_id"),
    )
    sparql = (
        f"SELECT ?t ?a WHERE {{ ?r {txn} ?t ; {amt} ?a ; {day} ?d . "
        f'FILTER(?d >= "2026-07-28" && ?d < "2026-07-30") }}'
    )
    rewritten = made_optional(DATED, sparql)
    assert f"OPTIONAL {{ ?r {amt} ?a }}" in rewritten
    asked = asked_periods(DATED, rewritten)
    assert asked == asked_periods(DATED, sparql)
    assert asked["dw.sales"].bounds == (
        ("base_dt", ">=", "2026-07-28"),
        ("base_dt", "<", "2026-07-30"),
    )
