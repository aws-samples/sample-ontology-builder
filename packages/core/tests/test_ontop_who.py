"""Who each row is, through the Ontop mapping (D22 id.per_group): an identifier a group's
rows leave empty, saying who they are in another identifier, is read as the person each
row is wherever the mapping reads it, so a count of its distinct values counts persons.

The oracle is the W3C reading of the mapping (tests/r2rml.py over the rows view run in
DuckDB), set against SQL written by hand.
"""

import pytest
import sqlglot
from r2rml import materialize
from test_query_semantics import column, join, loaded, snapshot, table

from core.knowledge.model import RowIdentity
from core.knowledge.ontop import db_metadata
from core.knowledge.ontop_rows import ExpandError, expand, read_as, who_columns
from core.knowledge.rdf import RR, column_property, join_property, mapping_graph
from core.query.firewall import DataScope, visible

DAY = "2026-07-29"

PAYS = table(
    "dw.pays",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("pay_id", "string", "identifier"),
        column("unit_cd", "string", "code"),
        column("account_ref", "string", "identifier"),
        column("alt_ref", "bigint", "identifier"),
        column("amt", "double", "measure"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": DAY},
    grain_columns=["pay_id"],
    key_columns=["base_dt", "pay_id"],
    key_verified=True,
    row_identities=[
        RowIdentity(column="account_ref", marker="~", instead="alt_ref", groups={"unit_cd": ["B"]})
    ],
)
ACCOUNTS = table(
    "dw.accounts",
    [column("account_ref", "string", "identifier"), column("tier_cd", "string", "code")],
    role="dimension",
    grain_columns=["account_ref"],
    key_columns=["account_ref"],
    key_verified=True,
)
TO_ACCOUNT = join("dw.pays", "dw.accounts", ("account_ref", "account_ref")).model_copy(
    update={"coverage": 1.0, "parent_unique": True}
)
SNAPSHOT = snapshot([PAYS, ACCOUNTS], [TO_ACCOUNT])
ROWS = {
    "dw.pays": [
        (DAY, "p1", "A", "a1", None, 10.0),
        (DAY, "p2", "A", "a1", None, 5.0),
        (DAY, "p3", "A", "a2", None, 7.0),
        # Unit B keys its payers by the other identifier: the marker in account_ref.
        (DAY, "p4", "B", "~", 101, 3.0),
        (DAY, "p5", "B", "~", 102, 4.0),
        (DAY, "p6", "B", "~", 101, 6.0),
    ],
    # An account whose own reference is the marker: no row of unit B is that account.
    "dw.accounts": [("a1", "GOLD"), ("a2", "SILVER"), ("~", "NONE")],
}


def _p(table_id: str, name: str) -> str:
    return f"<{column_property(SNAPSHOT, table_id, name)}>"


def _sparql(query: str) -> list[tuple]:
    graph = materialize(loaded(SNAPSHOT, ROWS), SNAPSHOT, mapping_graph(SNAPSHOT))
    return [
        tuple(v.toPython() if v is not None else None for v in row) for row in graph.query(query)
    ]


def _duck(sql: str) -> list[tuple]:
    [duck] = sqlglot.transpile(sql, read="trino", write="duckdb")
    return loaded(SNAPSHOT, ROWS).sql(duck).fetchall()


def test_a_count_of_distinct_identifiers_counts_persons_not_the_marker_once():
    by_hand = _duck(
        "SELECT count(DISTINCT CASE WHEN account_ref = '~' THEN 'alt_ref|' || "
        "CAST(alt_ref AS VARCHAR) ELSE account_ref END) FROM dw.pays"
    )
    [[payers]] = _sparql(
        f"SELECT (COUNT(DISTINCT ?a) AS ?n) WHERE {{ ?r {_p('dw.pays', 'account_ref')} ?a }}"
    )
    assert by_hand == [(4,)]
    assert payers == 4  # a1, a2, and the two of unit B, never "~" as one


def test_a_breakdown_by_group_counts_each_groups_persons():
    found = _sparql(
        f"SELECT ?u (COUNT(DISTINCT ?a) AS ?n) WHERE {{ ?r {_p('dw.pays', 'unit_cd')} ?u . "
        f"?r {_p('dw.pays', 'account_ref')} ?a }} GROUP BY ?u"
    )
    assert sorted(found) == [("A", 2), ("B", 2)]


def test_a_condition_on_a_reference_finds_its_rows_as_before():
    [[total]] = _sparql(
        f'SELECT (SUM(?m) AS ?s) WHERE {{ ?r {_p("dw.pays", "account_ref")} "a1" . '
        f"?r {_p('dw.pays', 'amt')} ?m }}"
    )
    assert total == 15.0


def test_a_join_meets_on_who_each_row_is_so_the_marker_meets_no_account():
    """A row of unit B is the person its other identifier names, not the account whose own
    reference is the marker; a1 and a2 still meet theirs."""
    found = _sparql(
        f"SELECT ?t (SUM(?m) AS ?s) WHERE {{ ?r {_p('dw.pays', 'amt')} ?m . "
        f"?r <{join_property(SNAPSHOT, TO_ACCOUNT.id)}> ?k . "
        f"?k {_p('dw.accounts', 'tier_cd')} ?t }} GROUP BY ?t"
    )
    assert sorted(found) == [("GOLD", 15.0), ("SILVER", 7.0)]


def test_ontop_is_told_who_each_row_is_as_text_and_its_sql_reads_it_from_the_view():
    [name] = [n for n, _ in who_columns(PAYS)]
    assert read_as(PAYS, "account_ref") == name and read_as(PAYS, "amt") == "amt"
    assert read_as(ACCOUNTS, "account_ref") == "account_ref"
    relations = {tuple(r["name"]): r for r in db_metadata(SNAPSHOT)["relations"]}
    pays = relations[('"knoria_rows_v0001"', '"dw__pays"')]
    assert {"name": f'"{name}"', "datatype": "VARCHAR", "isNullable": True} in pays["columns"]
    # The join meets on who each row is: its coverage was counted on the raw values, so no
    # foreign key is claimed for it.
    assert not pays["foreignKeys"]
    ontop = (
        f'SELECT COUNT(DISTINCT r1."{name}") AS "n"\n'
        'FROM "knoria_rows_v0001"."dw__pays" r1\n'
        f'WHERE r1."{name}" IS NOT NULL'
    )
    assert _duck(expand(ontop, SNAPSHOT).sql) == [(4,)]


def test_a_person_kept_from_the_other_identifier_reads_the_rows_and_not_who_they_are():
    """The mapping is the project's, its rows are read by the person's own view: a query of theirs
    that asks nothing of who the rows are is answered, and one that does is not run."""
    seen = visible(SNAPSHOT, DataScope(denied_columns=frozenset({"dw.pays.alt_ref"})))
    pays = 'FROM "knoria_rows_v0001"."dw__pays" r1'
    [name] = [n for n, _ in who_columns(PAYS)]
    total = f'SELECT r1."unit_cd" AS "u", SUM(r1."amt") AS "s" {pays} GROUP BY r1."unit_cd"'
    read = expand(total, seen).sql
    assert "alt_ref" not in read and sorted(_duck(read)) == [("A", 22.0), ("B", 13.0)]
    with pytest.raises(ExpandError) as refused:
        expand(f'SELECT COUNT(DISTINCT r1."{name}") AS "n" {pays}', seen)
    assert name in str(refused.value) and "alt_ref" not in str(refused.value)
    # Read by its place among them all, whichever of them this person may read.
    assert read_as(seen.table("dw.pays"), "account_ref") == name


def test_a_table_with_no_row_identity_is_mapped_as_it_was():
    plain = SNAPSHOT.model_copy(
        update={"tables": [PAYS.model_copy(update={"row_identities": []}), ACCOUNTS]}
    )
    assert who_columns(plain.tables[0]) == []
    read = {str(o) for o in mapping_graph(plain).objects(None, RR.column)}
    assert '"account_ref"' in read and not any("knoria_who" in r for r in read)
