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
  all the same, a hub's key being no value that says nothing; joined where the column's name
  says it is the key's, of a list long enough that one word tells, or the label the analysis
  gave it is the parent's own.
"""

import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import linkbench
from test_query_semantics import column, join, snapshot, table

from core.analysis import link
from core.analysis.interpret import ColumnMeaning, InterpretationResult, TableInterpretation
from core.analysis.link_relationships import (
    BESIDE_KEY,
    CODES_ALONE,
    LOW_CARDINALITY_PARENT,
    PARENTS_ALIKE,
    SHORT_NAME,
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


PORTS = ["ALD", "BRN", "CRH", "DNM", "EIL", "FES", "GRV", "HAL", "INV", "STR"]


def ports(count=10):
    """Ten ports, or more, by a code of three letters, held by seven columns of other tables,
    and eight shelves by one letter, held by six columns of grades (A to E)."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    codes = [*PORTS, *(f"Q{letter}Z" for letter in "ABCDEFGHIJKLMN")][:count]
    db.execute(
        f"CREATE TABLE tpch.port AS SELECT {codes}[1 + i] AS prt_cd, 'port ' || i AS title "
        f"FROM range({count}) t(i)"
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
        f"{codes}[1 + i % {count - 1}] AS end_a, {codes}[1 + (i * 3 + 1) % {count}] AS end_b, "
        f"{grades} FROM range(40) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.sailing AS SELECT CAST(260000 + i AS BIGINT) AS slg_no, "
        f"{codes}[1 + i % {count}] AS p_dep, {codes}[1 + (i * 7) % {count}] AS p_arr, "
        f"{codes}[1 + (i * 11) % {count}] AS base_prt, {codes}[1 + (i * 13) % {count}] AS prt_via, "
        f"{codes}[1 + i % 2] AS prt_side, {grades} FROM range(2000) t(i)"
    )
    return db


@pytest.mark.parametrize("count", [10, 24])
def test_a_code_many_columns_hold_is_a_hubs_key_where_a_table_is_keyed_by_it(count):
    db = ports(count)
    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))
    assert "ALD" in result.widespread_values
    to_port = {
        r.pairs[0].child: (r.status, r.why)
        for r in result.relationships
        if len(r.pairs) == 1 and r.parent_table == "tpch.port"
    }
    # The codes alone, whoever's they are, name no parent: kept for a person to confirm.
    alone = ("shared_domain", CODES_ALONE)
    assert {name: to_port[name] for name in ("end_a", "end_b", "p_dep", "p_arr")} == {
        name: alone for name in ("end_a", "end_b", "p_dep", "p_arr")
    }
    # Named for the key, its role before it or after: joined, but of a short list, whose one
    # word may be anything's.
    assert to_port["base_prt"] == to_port["prt_via"] == (("join", "") if count > 20 else alone)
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


def test_a_column_measured_to_name_rows_of_its_own_table_joins_it_whatever_it_is_called():
    """Its words are of the table's own thing and name no column: what was measured of its rows
    does (analysis/own_rows.py). Of the key itself, or of a column no longer read as naming
    anything, it proposes nothing."""
    manager = "the one this one answers to"
    known = staff_knowledge()
    said = known.model_copy(
        update={
            "tables": [
                t.model_copy(
                    update={
                        "columns": [
                            c.model_copy(update={"description": manager})
                            if c.name == "reports_to"
                            else c
                            for c in t.columns
                        ]
                    }
                )
                for t in known.tables
            ]
        }
    )

    def proposed(known, own=None):
        return {
            (r.pairs[0].child, r.parent_table)
            for r in described_candidates(known, own)
            if r.child_table == "tpch.employee"
        }

    assert proposed(said) == set()
    own = {"tpch.employee": ["reports_to"]}
    assert proposed(said, own) == {("reports_to", "tpch.employee")} == proposed(known, own)
    assert proposed(said, {"tpch.employee": ["employee_id", "gone"]}) == set()
    assert proposed(said, {"tpch.customer": ["reports_to"]}) == set()
    measured = measure_described_joins(said, linkbench.querier(staff()), own)
    [join] = [j for j in measured.joins if j.child_table == "tpch.employee"]
    assert (join.pairs, join.parent_table) == ([("reports_to", "employee_id")], "tpch.employee")
    # A column bearing another table's key by name is that one's, whatever its values come to.
    of_a_genre = [
        t.model_copy(
            update={
                "columns": [
                    c.model_copy(update={"name": "genre_id"}) if c.name == "reports_to" else c
                    for c in t.columns
                ]
            }
        )
        if t.id == "tpch.employee"
        else t.model_copy(update={"role": "dimension"})
        for t in said.tables
    ]
    named = said.model_copy(update={"tables": of_a_genre})
    assert proposed(named, {"tpch.employee": ["genre_id"]}) == {("genre_id", "tpch.genre")}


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


def ports_knowledge(*, codes=PORTS, held=PORTS, reason=CODES_ALONE, role="code", daily=False):
    """The ports' knowledge as the link stage leaves it: the `codes` of the port table that
    each column holds (`held`) kept as pairs to confirm, for want of a name."""

    def read(name, label, text=""):
        return column(name, "string", role, description=text, label=label, values=held)

    port = table(
        "tpch.port",
        [
            column("prt_cd", "string", "identifier", label="Port code", values=codes),
            column("dt", "date", "attribute"),
        ],
        role="dimension",
        label="Port",
        key_columns=["dt", "prt_cd"] if daily else ["prt_cd"],
        temporal_partition_keys=["dt"] if daily else [],
        key_verified=True,
    )
    route = table(
        "tpch.route",
        [
            column("rte_cd", "string", "identifier"),
            read("end_a", "First end", "Code of the port at the first end of the route."),
            read("end_b", "Port code"),
        ],
        role="dimension",
        label="Ferry routes",
        key_columns=["rte_cd"],
        key_verified=True,
    )
    sailing = table(
        "tpch.sailing",
        [
            column("slg_no", "bigint", "identifier"),
            read("p_dep", "Departure", "Where the sailing starts."),
            read("p_arr", "Arrival port"),
        ],
        label="Sailing",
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


def test_a_pair_wanting_a_name_joins_where_the_columns_label_is_the_parents():
    def proposed(**how):
        return {
            (r.child_table, r.pairs[0].child, r.parent_table)
            for r in described_candidates(ports_knowledge(**how))
        }

    # The key's own label. One that says more (p_arr, "Arrival port") may be a role or
    # another list of ports, a port only spoken of in the description (end_a) names nothing
    # sure, and p_dep names no table.
    labelled = {("tpch.route", "end_b", "tpch.port")}
    assert proposed() == proposed(reason=LOW_CARDINALITY_PARENT) == labelled
    # Of a few keys: few of the codes, other values beside them, or letters every list holds.
    few = {"reason": LOW_CARDINALITY_PARENT}
    letters = list("ABCDEFGH")
    assert proposed(held=PORTS[:4], **few) == set()
    assert proposed(held=[*PORTS[:6], "XXX", "YYY"], **few) == set()
    assert proposed(codes=letters, held=letters, **few) == set()
    # A figure, a pair left for another reason, and ports keyed anew each day (every day's
    # rows would be read).
    assert proposed(role="measure") == proposed(reason=PARENTS_ALIKE) == set()
    assert proposed(daily=True) == set()
    # Measured, the pair is a join, and no longer one to confirm.
    measured = measure_described_joins(ports_knowledge(), linkbench.querier(ports()))
    assert {(j.child_table, *j.pairs, j.parent_table) for j in measured.joins} == {
        ("tpch.route", ("end_b", "prt_cd"), "tpch.port"),
    }
    assert {p.column for p in measured.unconfirmed_pairs} == {"end_a", "p_dep", "p_arr"}


def _proposes(child, parent, *, reason, role, kind="string", values=PORTS):
    """Whether a pair kept to confirm is proposed as a join, of a column read as `child` (its
    table's label, its own, its description) and a key read as `parent` (its table and name,
    the table's label, its own)."""
    (of, label, text), (key, parent_label, key_label) = child, parent
    name, key = key.split(".")
    held = table(
        "d.held",
        [
            column("row_no", "bigint", "identifier"),
            column("x", kind, role, label=label, description=text, values=values),
        ],
        label=of,
        key_columns=["row_no"],
        key_verified=True,
    )
    parents = table(
        f"d.{name}",
        [column(key, kind, "identifier", label=key_label, values=values)],
        role="dimension",
        label=parent_label,
        key_columns=[key],
        key_verified=True,
    )
    known = snapshot([held, parents])
    known.unconfirmed_pairs = [
        UnconfirmedPair(
            id="p",
            table="d.held",
            column="x",
            other_table=f"d.{name}",
            other_column=key,
            shared=len(values),
            overlap=1.0,
            reason=reason,
        )
    ]
    return [(r.pairs[0].child, r.parent_table) for r in described_candidates(known)] == [
        ("x", f"d.{name}")
    ]


@pytest.mark.parametrize("role", ["code", "dimension"])
@pytest.mark.parametrize(
    ("child", "parent", "joined"),
    [
        (("Handler", "Branch code", ""), ("branch.br_cd", "Branch", "Branch code"), True),
        (("운항", "항구", ""), ("port.prt_cd", "항구", "항구 코드"), True),
        (("配食実績", "献立番号", ""), ("menu.mn_no", "献立マスタ", "献立番号"), True),
        (("Member", "Member grade", ""), ("grade.grd_cd", "Member grade", "Grade code"), True),
        # What more it says is a role, or makes another list of it: no label tells which.
        (
            ("Handler", "Sits at (branch code)", ""),
            ("branch.br_cd", "Branch", "Branch code"),
            False,
        ),
        (("운항", "도착 항구", ""), ("port.prt_cd", "항구", "항구 코드"), False),
        (("配食実績", "主献立番号", ""), ("menu.mn_no", "献立マスタ", "献立番号"), False),
        (("Partner", "Quality grade", ""), ("grade.grd_cd", "Member grade", "Grade code"), False),
        (("협력사", "인증 등급", ""), ("grade.grd_cd", "회원 등급", "등급 코드"), False),
        (("접수", "보험회사 코드", ""), ("company.co_cd", "계열 회사", "회사 코드"), False),
        (
            ("Claim", "Insurance company code", ""),
            ("company.co_cd", "Company", "Company code"),
            False,
        ),
        (("상품", "과세 지역 코드", ""), ("region.rgn_cd", "지역", "지역 코드"), False),
        # The key's own label, any grade's: the table says whose grades they are.
        (("상품", "등급 코드", ""), ("grade.grd_cd", "회원 등급", "등급 코드"), False),
        # The parent only spoken of: where the thing is, what it is part of, a like word.
        (
            ("불량", "공정", "공장 안에서 불량이 발견된 공정의 코드"),
            ("plant.plt_cd", "공장", "공장 코드"),
            False,
        ),
        (
            ("Defects", "Process step", "Step of the plant process where the defect was found"),
            ("plant.plt_cd", "Plant", "Plant code"),
            False,
        ),
        (
            ("売上", "売場区分", "店舗内の売場の区分コード"),
            ("m_tenpo.tenpo_cd", "店舗", "店舗コード"),
            False,
        ),
        (
            ("Partner", "Partner level", "Certification grade of the reseller company"),
            ("grade.grade_code", "Grade", "Grade code"),
            False,
        ),
        # What a member has, and any table's status: neither says it is this table's.
        (("회원", "회원 상태", ""), ("sts.sts_cd", "상태", "상태 코드"), False),
        (("Visit", "Entry status code", ""), ("ord_status.sts_cd", "Orders", "Status code"), False),
    ],
)
def test_a_label_says_whose_code_a_column_holds_and_a_description_does_not(
    child, parent, joined, role
):
    for reason in (LOW_CARDINALITY_PARENT, CODES_ALONE):
        assert _proposes(child, parent, reason=reason, role=role) is joined


@pytest.mark.parametrize("label", ["상태", "상태 코드"])
def test_codes_of_digits_are_in_every_list_whatever_the_label(label):
    """A member's statuses 01 to 08, labelled as the table of an order's: 01 to 08 there too."""
    digits = [f"{n:02}" for n in range(1, 9)]
    parent = ("sts.sts_cd", "상태", "상태 코드")
    how = {"reason": LOW_CARDINALITY_PARENT, "role": "code"}
    assert not _proposes(("회원", label, ""), parent, values=digits, **how)
    assert _proposes(("회원", label, ""), parent, **how)


@pytest.mark.parametrize(
    ("child", "parent", "joined"),
    [
        (("Sailing", "Vessel ID", ""), ("vessel.vsl_id", "Vessel", "Vessel ID"), True),
        (("출고", "거래처 번호", ""), ("clnt.cln_no", "거래처", "거래처 번호"), True),
        (("출고", "보낸 거래처 번호", ""), ("clnt.cln_no", "거래처", "거래처 번호"), False),
        # How many there are, as said, or as a table's label may say it.
        (
            ("창고", "거래처 수", "창고가 맡은 거래처 수"),
            ("clnt.cln_no", "거래처", "거래처 번호"),
            False,
        ),
        (("Depot", "Client", ""), ("clnt.cln_no", "Client", "Client number"), False),
        (("Depot", "Clients", ""), ("clnt.cln_no", "Clients", "Client number"), False),
        (("Depot", "Served client", ""), ("clnt.cln_no", "Clients", "Client number"), False),
    ],
)
@pytest.mark.parametrize("kind", ["bigint", "string"])
def test_a_number_is_a_reference_by_its_keys_label_and_not_by_its_tables(
    child, parent, joined, kind
):
    numbers = {"kind": kind, "values": [str(n) for n in range(1, 9)], "reason": SHORT_NAME}
    assert _proposes(child, parent, role="code", **numbers) is joined
    # One read as a breakdown is no reference, whatever its label.
    assert not _proposes(child, parent, role="dimension", **numbers)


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
