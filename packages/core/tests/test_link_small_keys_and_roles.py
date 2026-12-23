"""References a store's schema holds that values and names alone do not find, and one they
find by coincidence (synthetic tables only):

- a small key (genres 1 to 25) named alike, one value of which happens to be compared:
  compared on every value, as a key all of whose values are widespread is;
- a role's key (a customer's support_rep_id of an employee) and a manager in the same
  table (reports_to), named by the analysis's reading of the column, measured;
- a billing postal code meeting the customer's postal code beside the customer_id join:
  unconfirmed;
- a small key's codes named by many columns (a port's, in both ends of a route and both
  ports of a sailing): held so widely that comparing by value sets them aside, and compared
  all the same, a hub's key being no value that says nothing; joined where the column's name,
  or the analysis's reading of it, names the key.
"""

import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent))
import linkbench
from test_query_semantics import column, join, snapshot, table

from core.analysis import link
from core.analysis.interpret import ColumnMeaning, InterpretationResult, TableInterpretation
from core.analysis.link_relationships import (
    BESIDE_KEY,
    COUNT_OR_REFERENCE,
    LOW_CARDINALITY_PARENT,
    PARENTS_ALIKE,
    Pair,
    Relationship,
)
from core.knowledge.assemble import beside_keys
from core.knowledge.described_joins import described_candidates, measure_described_joins
from core.knowledge.model import UnconfirmedPair


def joins(result):
    return {
        (r.child_table, tuple((p.child, p.parent) for p in r.pairs), r.parent_table)
        for r in result.relationships
        if r.status == "join"
    }


def music():
    """Genres 1..25 and media types 1..5; 3,500 tracks naming one of each, beside three
    numbers of 1 to 24: every genre value but 25 is held so widely it is not compared."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.genre AS SELECT CAST(i AS BIGINT) AS genre_id, "
        "'genre ' || i AS genre_name FROM range(1, 26) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.media_type AS SELECT CAST(i AS BIGINT) AS media_type_id, "
        "'media ' || i AS media_name FROM range(1, 6) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.track AS SELECT CAST(i AS BIGINT) AS track_id, "
        "'track ' || i AS track_name, CAST(1 + i % 25 AS BIGINT) AS genre_id, "
        "CAST(1 + i % 5 AS BIGINT) AS media_type_id, CAST(1 + i % 24 AS BIGINT) AS disc, "
        "CAST(1 + (i * 7) % 24 AS BIGINT) AS side, CAST(1 + (i * 11) % 24 AS BIGINT) AS take "
        "FROM range(1, 3501) t(i)"
    )
    return db


def test_a_small_key_named_alike_is_compared_on_every_value():
    db = music()
    found = joins(link.discover(linkbench.profiles(db), {}, linkbench.querier(db)))
    assert ("tpch.track", (("genre_id", "genre_id"),), "tpch.genre") in found
    assert ("tpch.track", (("media_type_id", "media_type_id"),), "tpch.media_type") in found
    # Numbers of 1 to 24 named after no key join nothing.
    assert not [j for j in found if j[1][0][0] in ("disc", "side", "take")]


def ports():
    """Ten ports by a code of three letters, held by seven columns of other tables, and
    eight shelves by one letter, held by six columns of grades (A to E)."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    codes = "['ALD','BRN','CRH','DNM','EIL','FES','GRV','HAL','INV','STR']"
    db.execute(
        f"CREATE TABLE tpch.port AS SELECT {codes}[1 + i] AS prt_cd, 'port ' || i AS title "
        "FROM range(10) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.shelf AS SELECT chr(CAST(65 + i AS INTEGER)) AS shelf_cd, "
        "'shelf ' || i AS title FROM range(8) t(i)"
    )
    grades = ", ".join(
        f"chr(CAST(65 + (i * {step}) % 5 AS INTEGER)) AS grade_{name}"
        for step, name in ((1, "hull"), (3, "crew"), (7, "food"))
    )
    db.execute(
        "CREATE TABLE tpch.route AS SELECT 'R' || (100 + i) AS rte_cd, "
        f"{codes}[1 + i % 9] AS end_a, {codes}[1 + (i * 3 + 1) % 10] AS end_b, {grades} "
        "FROM range(40) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.sailing AS SELECT CAST(260000 + i AS BIGINT) AS slg_no, "
        f"{codes}[1 + i % 10] AS p_dep, {codes}[1 + (i * 7) % 10] AS p_arr, "
        f"{codes}[1 + (i * 3) % 10] AS base_prt, {codes}[1 + (i * 9) % 10] AS prt_via, "
        f"{codes}[1 + i % 2] AS prt_side, {grades} FROM range(2000) t(i)"
    )
    return db


def test_a_code_many_columns_hold_is_a_hubs_key_where_a_table_is_keyed_by_it():
    db = ports()
    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))
    assert "ALD" in result.widespread_values
    to_port = {
        r.pairs[0].child: (r.status, r.why)
        for r in result.relationships
        if len(r.pairs) == 1 and r.parent_table == "tpch.port"
    }
    # Named for the key, its role before it or after: joined.
    assert to_port["base_prt"] == to_port["prt_via"] == ("join", "")
    # Values alone tie nothing to so few keys: kept for a person to confirm.
    alone = ("shared_domain", LOW_CARDINALITY_PARENT)
    assert {name: to_port[name] for name in ("end_a", "end_b", "p_dep", "p_arr")} == {
        name: alone for name in ("end_a", "end_b", "p_dep", "p_arr")
    }
    # Two codes under the key's word may be anything's (a side of the port), and one letter
    # is in every list: neither is even kept.
    assert "prt_side" not in to_port
    assert not [r for r in result.relationships if r.parent_table == "tpch.shelf"]


def staff():
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.employee AS SELECT CAST(i AS BIGINT) AS employee_id, "
        "'name ' || i AS first_name, "
        "CASE WHEN i = 1 THEN NULL ELSE CAST(1 + (i - 2) // 3 AS BIGINT) END AS reports_to "
        "FROM range(1, 9) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.customer AS SELECT CAST(i AS BIGINT) AS customer_id, "
        "CAST(3 + i % 3 AS BIGINT) AS support_rep_id, CAST(1 + i % 3 AS BIGINT) AS tier "
        "FROM range(1, 60) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.genre AS SELECT CAST(i AS BIGINT) AS genre_id FROM range(1, 26) t(i)"
    )
    return db


def staff_knowledge(*, support="고객을 담당하는 지원 직원의 식별자", tier="고객 등급 번호"):
    employee = table(
        "tpch.employee",
        [
            column("employee_id", "bigint", "identifier"),
            column("first_name", "string", "attribute"),
            column(
                "reports_to",
                "bigint",
                "identifier",
                description="이 직원이 보고하는 상급자의 employee_id",
            ),
        ],
        role="dimension",
        label="직원",
        key_columns=["employee_id"],
        key_verified=True,
    )
    customer = table(
        "tpch.customer",
        [
            column("customer_id", "bigint", "identifier"),
            column("support_rep_id", "bigint", "identifier", description=support),
            column("tier", "bigint", "identifier", description=tier),
        ],
        role="dimension",
        label="고객",
        key_columns=["customer_id"],
        key_verified=True,
    )
    genre = table(
        "tpch.genre",
        [column("genre_id", "bigint", "identifier")],
        role="dictionary",
        label="장르",
        key_columns=["genre_id"],
        key_verified=True,
    )
    return snapshot([employee, customer, genre])


def test_a_role_key_and_a_manager_named_by_the_reading_join_as_measured():
    db = staff()
    known = staff_knowledge()
    proposed = {
        (r.child_table, r.pairs[0].child, r.parent_table) for r in described_candidates(known)
    }
    # The tier names no table: nothing proposed for it.
    assert proposed == {
        ("tpch.customer", "support_rep_id", "tpch.employee"),
        ("tpch.employee", "reports_to", "tpch.employee"),
    }
    measured = measure_described_joins(known, linkbench.querier(db))
    added = {(j.child_table, j.pairs[0], j.parent_table) for j in measured.joins}
    assert added == {
        ("tpch.customer", ("support_rep_id", "employee_id"), "tpch.employee"),
        ("tpch.employee", ("reports_to", "employee_id"), "tpch.employee"),
    }


def test_a_reading_naming_two_tables_or_a_key_holding_no_value_joins_nothing():
    db = staff()
    # Two tables named: no one parent.
    two = staff_knowledge(support="지원 직원의 식별자, 장르 담당")
    assert not [r for r in described_candidates(two) if r.pairs[0].child == "support_rep_id"]
    # Named, but its values are no employee's key: the values decide, no join.
    db.execute("UPDATE tpch.customer SET support_rep_id = support_rep_id + 100")
    measured = measure_described_joins(staff_knowledge(), linkbench.querier(db))
    assert ("support_rep_id", "employee_id") not in {j.pairs[0] for j in measured.joins}


def _read(table_id, roles):
    return InterpretationResult(
        database="d",
        table=table_id,
        status="interpreted",
        interpretation=TableInterpretation(
            description="",
            role="event",
            grain="",
            grain_columns=[],
            concepts=[],
            columns=[
                ColumnMeaning(column=name, label=name, description="", role=role)
                for name, role in roles.items()
            ],
        ),
    )


PORTS = ["ALD", "BRN", "CRH", "DNM", "EIL", "FES", "GRV", "HAL", "INV", "STR"]


def ports_knowledge(*, codes=PORTS, held=PORTS, reason=LOW_CARDINALITY_PARENT, role="code", **said):
    """The ports' knowledge as the link stage leaves it: the `codes` of the port table that
    each column holds (`held`) kept as pairs to confirm, for want of a name."""

    def described(name, text="", label=""):
        return column(
            name, "string", role, description=said.get(name, text), label=label, values=held
        )

    port = table(
        "tpch.port",
        [column("prt_cd", "string", "identifier", values=codes)],
        role="dimension",
        label="Ferry Port",
        key_columns=["prt_cd"],
        key_verified=True,
    )
    route = table(
        "tpch.route",
        [
            column("rte_cd", "string", "identifier"),
            described("end_a", "Code of the first end port of the route."),
            described("end_b", label="End B port code"),
        ],
        role="dimension",
        label="Ferry Routes",
        key_columns=["rte_cd"],
        key_verified=True,
    )
    sailing = table(
        "tpch.sailing",
        [
            column("slg_no", "bigint", "identifier"),
            described("p_dep", "Where the sailing starts."),
            described("p_arr", "The port at the far end of the route."),
        ],
        key_columns=["slg_no"],
        key_verified=True,
    )
    known = snapshot([port, route, sailing])
    known.unconfirmed_pairs = [
        UnconfirmedPair(
            id=f"{child}.{name}~tpch.port.prt_cd",
            table=child,
            column=name,
            other_table="tpch.port",
            other_column="prt_cd",
            shared=len(set(held) & set(codes)),
            overlap=len(set(held) & set(codes)) / len(held),
            reason=reason,
        )
        for child, name in (
            ("tpch.route", "end_a"),
            ("tpch.route", "end_b"),
            ("tpch.sailing", "p_dep"),
            ("tpch.sailing", "p_arr"),
        )
    ]
    return known


def test_a_small_key_left_unconfirmed_joins_where_the_columns_words_name_its_table():
    def proposed(**how):
        return {
            (r.child_table, r.pairs[0].child, r.parent_table)
            for r in described_candidates(ports_knowledge(**how))
        }

    ends = {("tpch.route", "end_a", "tpch.port"), ("tpch.route", "end_b", "tpch.port")}
    # Its label or its description names the ports; one naming no table (p_dep), or a second
    # one beside them (p_arr), says nothing sure.
    assert proposed() == ends
    assert proposed(p_arr="The port of arrival.") == {
        *ends,
        ("tpch.sailing", "p_arr", "tpch.port"),
    }
    # Few of the codes, other values beside them, letters every list holds, a figure, or a
    # pair left for another reason: the words alone name no key.
    letters = list("ABCDEFGH")
    assert proposed(held=PORTS[:4]) == proposed(held=[*PORTS[:6], "XXX", "YYY"]) == set()
    assert proposed(codes=letters, held=letters) == proposed(role="measure") == set()
    assert proposed(reason=PARENTS_ALIKE) == set()
    # A count or a reference, by its name and its values: the words say which.
    assert proposed(codes=letters, held=letters, reason=COUNT_OR_REFERENCE) == ends
    # Measured, the pair is a join, and no longer one to confirm.
    measured = measure_described_joins(ports_knowledge(), linkbench.querier(ports()))
    assert {(j.child_table, *j.pairs, j.parent_table) for j in measured.joins} == {
        ("tpch.route", ("end_a", "prt_cd"), "tpch.port"),
        ("tpch.route", ("end_b", "prt_cd"), "tpch.port"),
    }
    assert {p.column for p in measured.unconfirmed_pairs} == {"p_dep", "p_arr"}


def test_an_address_meeting_an_address_beside_a_key_join_is_unconfirmed():
    def rel(child, parent):
        return Relationship(
            child_table="d.invoice",
            parent_table="d.customer",
            pairs=[Pair(child=child, parent=parent)],
            evidence=[],
            status="join",
            cardinality="N:1",
        )

    read = {
        "d.invoice": _read(
            "d.invoice", {"customer_id": "identifier", "billing_postal_code": "attribute"}
        ),
        "d.customer": _read(
            "d.customer", {"customer_id": "identifier", "postal_code": "attribute"}
        ),
    }
    kept = beside_keys(
        [rel("customer_id", "customer_id"), rel("billing_postal_code", "postal_code")], read
    )
    assert [(r.status, r.why) for r in kept] == [("join", ""), ("shared_domain", BESIDE_KEY)]
    # With no join onto the customer's identifier, the address join is the measurement's.
    alone = beside_keys([rel("billing_postal_code", "postal_code")], read)
    assert [r.status for r in alone] == ["join"]


def test_a_plan_compiles_beside_a_self_reference():
    from datetime import date

    from core.query.plan import compile_plan
    from core.query.spec import Dimension, Measure, QuerySpec

    known = staff_knowledge()
    known = known.model_copy(
        update={
            "joins": [
                join("tpch.customer", "tpch.employee", ("support_rep_id", "employee_id")),
                join("tpch.employee", "tpch.employee", ("reports_to", "employee_id")),
            ]
        }
    )
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="tpch.customer", aggregation="count", label="고객 수")],
        dimensions=[Dimension(table="tpch.employee", column="first_name", label="담당자")],
    )
    sql = compile_plan(known, spec, today_is=date(2026, 10, 25)).sql
    assert '"support_rep_id"' in sql
    count = QuerySpec(
        answerable=True,
        measures=[Measure(table="tpch.employee", aggregation="count", label="직원 수")],
        dimensions=[Dimension(table="tpch.employee", column="first_name", label="이름")],
    )
    assert compile_plan(known, count, today_is=date(2026, 10, 25)).sql


def test_a_declared_reference_of_attribute_columns_beside_a_key_join_is_kept():
    # An approver's email the catalog declares a foreign key to the account's contact
    # email, beside the owner's account_id: a reference someone wrote, measured, kept.
    from test_link_purchasing import linked

    from core.knowledge.assemble import assemble

    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.account AS SELECT CAST(i AS BIGINT) AS account_id, "
        "'Account ' || i AS account_name, 'person' || i || '@example.test' AS contact_email "
        "FROM range(40) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.invoice AS SELECT CAST(i AS BIGINT) AS invoice_id, "
        "CAST(i % 40 AS BIGINT) AS owner_id, "
        "'person' || ((i + 1) % 40) || '@example.test' AS approver_email, "
        "CAST(10 AS BIGINT) AS amount FROM range(60) t(i)"
    )
    comments = {
        ("invoice", "owner_id"): "Foreign key to account.account_id",
        ("invoice", "approver_email"): "Foreign key to account.contact_email",
    }
    measured, profiles, catalog = linked(db, comments)
    read = {
        "tpch.account": _read(
            "tpch.account",
            {"account_id": "identifier", "account_name": "attribute", "contact_email": "attribute"},
        ),
        "tpch.invoice": _read(
            "tpch.invoice",
            {"invoice_id": "identifier", "owner_id": "identifier", "approver_email": "attribute"},
        ),
    }
    known = assemble(
        project_id="p",
        version=1,
        source_id="s",
        run_id="r",
        catalog=catalog,
        profiles={f"{p.database}.{p.table}": p for p in profiles},
        relationships=measured.relationships,
        interpretations=read,
        dictionary_rows=measured.dictionary_rows,
    )
    pairs = {j.pairs[0] for j in known.joins if j.child_table == "tpch.invoice"}
    assert {("owner_id", "account_id"), ("approver_email", "contact_email")} <= pairs
    # Undeclared, the same pair of attributes is the coincidence the rule is for.
    [email] = [r for r in measured.relationships if r.pairs[0].child == "approver_email"]
    undeclared = email.model_copy(update={"declared": False})
    owner = [r for r in measured.relationships if r.pairs[0].child == "owner_id"]
    assert [r.why for r in beside_keys([*owner, undeclared], read)][-1] == BESIDE_KEY


def test_a_column_named_as_another_tables_key_proposes_it_whatever_it_was_read_as():
    """A rental's staff_id holds 1 and 2 (two employees): read as a code, no description
    naming the staff, and no join left from it (2026-12-02: the staff's store a document
    named as a rental's branch had no relation to be read through)."""
    staff_table = table(
        "dvd.staff",
        [column("staff_id", "bigint", "identifier"), column("store_id", "bigint", "identifier")],
        role="dimension",
        key_columns=["staff_id"],
        key_verified=True,
    )
    store = table(
        "dvd.store",
        [column("store_id", "bigint", "identifier")],
        role="dimension",
        key_columns=["store_id"],
        key_verified=True,
    )
    rental = table(
        "dvd.rental",
        [
            column("rental_id", "bigint", "identifier"),
            column("staff_id", "bigint", "code"),
            column("store_id", "bigint", "dimension"),
            column("amount", "decimal", "measure"),
        ],
        key_columns=["rental_id"],
        key_verified=True,
    )
    known = snapshot([staff_table, store, rental])
    proposed = {
        (r.child_table, r.pairs[0].child, r.parent_table) for r in described_candidates(known)
    }
    assert proposed == {
        ("dvd.rental", "staff_id", "dvd.staff"),
        ("dvd.rental", "store_id", "dvd.store"),
        ("dvd.staff", "store_id", "dvd.store"),
    }


def test_a_code_named_as_a_dictionarys_key_is_read_through_its_code_domain_not_joined():
    codes = table(
        "dw.status_code",
        [column("status_cd", "string", "code")],
        role="dictionary",
        key_columns=["status_cd"],
        key_verified=True,
    )
    orders = table(
        "dw.orders",
        [column("order_id", "bigint", "identifier"), column("status_cd", "string", "code")],
        key_columns=["order_id"],
        key_verified=True,
    )
    assert described_candidates(snapshot([codes, orders])) == []
