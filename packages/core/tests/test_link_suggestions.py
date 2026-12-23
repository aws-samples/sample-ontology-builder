"""Pairs only a short word, or a list's codes, suggest (core.analysis.link_suggestions): a
join where the child's name says whose key it holds, and else kept for a person to confirm or
not at all, whatever share of its values the key holds. Synthetic warehouses of the shapes in
which such a column is another thing's: masters numbered by one letter, statuses written in
tens, a count of clients, one service center a city, an invoice's line beside a production
line."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import linkbench

from core.analysis import link
from core.analysis.link_relationships import Pair, Relationship

JOIN = ("join", "")
SHORT_NAME = ("shared_domain", "link.short_name")
CODES_ALONE = ("shared_domain", "link.codes_alone")


def discovered(*tables: str) -> link.LinkResult:
    """What the link stage finds in a schema of these tables ("name AS SELECT ...")."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    for table in tables:
        db.execute(f"CREATE TABLE tpch.{table}")
    return link.discover(linkbench.profiles(db), {}, linkbench.querier(db))


def pairs(*tables: str) -> dict[str, tuple[str, str]]:
    """Each pair found, "child.column > parent.column" (composites: a.x+y), and its verdict."""

    def side(table: str, names: list[str]) -> str:
        return f"{table.removeprefix('tpch.')}.{'+'.join(names)}"

    return {
        f"{side(r.child_table, [p.child for p in r.pairs])} > "
        f"{side(r.parent_table, [p.parent for p in r.pairs])}": (r.status, r.why)
        for r in discovered(*tables).relationships
    }


def joined(found: dict[str, tuple[str, str]]) -> set[str]:
    return {pair for pair, verdict in found.items() if verdict == JOIN}


def drawn(values: list[object], salt: str, kind: str = "VARCHAR") -> str:
    """One of `values`, drawn from the row's number."""
    listed = ", ".join(f"'{v}'" for v in values)
    at = f"1 + CAST(hash(i, '{salt}') % {len(values)} AS BIGINT)"
    return f"CAST([{listed}][{at}] AS {kind})"


def keyed(name: str, key: str, values: list[object], kind: str = "VARCHAR") -> str:
    """A table of one row a value, keyed by it."""
    listed = ", ".join(f"'{v}'" for v in values)
    chosen = f"CAST(v AS {kind}) AS {key}, 'of ' || v AS title"
    return f"{name} AS SELECT {chosen} FROM unnest([{listed}]) t(v)"


def rows(name: str, count: int, first: int, /, **columns: str) -> str:
    """A table of `count` rows numbered from `first`, holding these columns."""
    own = ", ".join(f"{said} AS {column}" for column, said in columns.items())
    return f"{name} AS SELECT CAST({first} + i AS BIGINT) AS row_no, {own} FROM range({count}) t(i)"


@pytest.mark.parametrize("facts", [["sales"], ["sales", "claim", "work_log"]])
def test_masters_numbered_by_one_letter_are_not_told_apart_by_their_values(facts):
    """Customers C0001 to C0200, contracts C0001 to C0080: every contract's code is some
    customer's too, and only the names say whose, whether few columns hold the codes (and
    their values are compared) or many."""

    def codes(letter: str, count: int) -> list[object]:
        return [f"{letter}{n:04}" for n in range(1, count + 1)]

    masters = {
        "customer": codes("C", 200),
        "contract": codes("C", 80),
        "product": codes("P", 150),
        "project": codes("P", 40),
    }
    found = pairs(
        *(keyed(name, f"{name}_cd", held) for name, held in masters.items()),
        *(
            rows(
                fact,
                3000,
                1_000_000 * (at + 3),
                **{f"{name}_cd": drawn(held, f"{fact}{name}") for name, held in masters.items()},
            )
            for at, fact in enumerate(facts)
        ),
    )
    assert joined(found) == {
        f"{fact}.{name}_cd > {name}.{name}_cd" for fact in facts for name in masters
    }


@pytest.mark.parametrize("declared", [False, True])
def test_a_masters_key_is_another_masters_where_the_source_declares_it(declared):
    """Every VIP is a customer, by a number of the same letter: the values do not say so (a
    contract's would be some customer's as well), the source may."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    for name, key, count in (("customer", "customer_cd", 200), ("vip", "vip_cd", 80)):
        codes = [f"C{n:04}" for n in range(1, count + 1)]
        db.execute(f"CREATE TABLE tpch.{keyed(name, key, codes)}")
    said = Relationship(
        child_table="tpch.vip",
        parent_table="tpch.customer",
        pairs=[Pair(child="vip_cd", parent="customer_cd")],
        evidence=[],
    )
    result = link.discover(
        linkbench.profiles(db), {}, linkbench.querier(db), provided=[said] if declared else []
    )
    [rel] = [r for r in result.relationships if r.child_table == "tpch.vip"]
    assert (rel.status, rel.why) == (JOIN if declared else CODES_ALONE)


@pytest.mark.parametrize("kind", ["BIGINT", "VARCHAR"])
def test_a_status_written_in_tens_is_its_own_tables_where_a_word_says_whose(kind):
    """Statuses, types and grades of 10, 20, 30, a table of each for one thing only: a
    payment's type, a member's status and a product's grade hold the same numbers."""
    tens = list(range(10, 100, 10))
    found = pairs(
        keyed("tb_ord_status", "sts_cd", tens, kind),
        keyed("tb_cust_type", "typ_cd", tens[:5], kind),
        keyed("tb_mbr_grade", "grd_cd", tens[:5], kind),
        rows("tb_ord", 4000, 700_001, ord_sts=drawn(tens, "a", kind)),
        rows(
            "tb_mbr",
            900,
            100_001,
            mbr_sts=drawn(tens[:4], "b", kind),
            mbr_grd=drawn(tens[:5], "c", kind),
        ),
        rows(
            "tb_pay",
            3000,
            500_001,
            pay_typ=drawn(tens[:5], "d", kind),
            pay_sts=drawn(tens[:6], "e", kind),
        ),
        rows("tb_prd", 300, 200_001, qlt_grd=drawn(tens[:4], "f", kind)),
        rows("tb_dlv", 2500, 800_001, sts_chg_rsn=drawn(tens[:7], "g", kind)),
    )
    assert joined(found) == {
        "tb_ord.ord_sts > tb_ord_status.sts_cd",
        "tb_mbr.mbr_grd > tb_mbr_grade.grd_cd",
    }


@pytest.mark.parametrize("largest", [14, 55])
def test_one_large_count_makes_no_reference_of_a_count(largest):
    """How many of the 60 clients each depot serves, 3 to 14 but for one depot: a sample that
    holds that row and one that does not say the same of the column."""
    found = pairs(
        keyed("clnt", "cln_no", list(range(1, 61)), "BIGINT"),
        keyed("haulier", "hlr_no", list(range(101, 127)), "BIGINT"),
        "depot AS SELECT 'depot ' || i AS depot_name, CAST(CASE WHEN i = 7 THEN "
        f"{largest} ELSE 3 + (i * 5) % 12 END AS BIGINT) AS cln FROM range(300) t(i)",
    )
    assert found["depot.cln > clnt.cln_no"] == SHORT_NAME


def test_a_column_no_row_happens_to_repeat_keys_nothing():
    """One service center a city: no customer's city is a service center's, whoever's city it
    is and whatever the column is called."""
    cities = [f"{name}{end}" for name in ("NORTH", "SOUTH", "UPPER") for end in "ABCDEFGH"]
    found = pairs(
        "service_center AS SELECT CAST(901 + i AS BIGINT) AS center_no, 'center ' || i AS title, "
        f"[{', '.join(repr(c) for c in cities)}][1 + i] AS city FROM range(24) t(i)",
        *(
            rows(name, count, first, city=drawn(cities, name))
            for name, count, first in (
                ("customer", 3000, 100_001),
                ("supplier", 400, 200_001),
                ("store", 200, 300_001),
                ("campaign", 300, 500_001),
            )
        ),
        rows("visit", 5000, 400_001, visit_city=drawn(cities, "visit")),
    )
    assert not [pair for pair in found if pair.endswith("service_center.city")]


def test_a_status_many_tables_have_is_no_orders_status_by_a_few_of_its_codes():
    """An order's statuses beside a payment's, a refund's and a coupon's, some of whose codes
    are the same words."""
    statuses = ["NEW", "PAID", "DONE", "CANCEL", "HOLD", "RETURN"]
    held = {
        "payment": ("status_cd", ["NEW", "DONE", "CANCEL", "HOLD"]),
        "refund": ("status_cd", ["NEW", "DONE", "CANCEL", "REJECT"]),
        "coupon": ("status_cd", ["NEW", "DONE", "CANCEL", "EXPIRED", "USED"]),
        "member": ("join_status", ["NEW", "HOLD", "DONE", "LEFT"]),
        "etl_job": ("run_status", ["NEW", "DONE", "HOLD", "CANCEL", "FAILED"]),
    }
    found = pairs(
        keyed("order_status", "status_cd", statuses),
        rows("orders", 4000, 700_001, order_status_cd=drawn(statuses, "o")),
        *(
            rows(name, 900, 100_001 * (at + 1), **{column: drawn(codes, name)})
            for at, (name, (column, codes)) in enumerate(held.items())
        ),
    )
    assert joined(found) == {"orders.order_status_cd > order_status.status_cd"}


def test_an_invoices_line_refers_to_its_invoices_line_and_to_no_production_line():
    """Nine production lines, and invoices of up to seven lines: a shipped line is its
    invoice's, by the invoice's number and the line's together."""
    found = pairs(
        keyed("line", "ln_no", list(range(1, 10)), "BIGINT"),
        "invoice_item AS SELECT CAST(260001 + o AS BIGINT) AS inv_no, CAST(n AS BIGINT) AS ln, "
        "CAST(1 + hash(o * 8 + n, 'q') % 60 AS BIGINT) AS amount "
        "FROM range(22000) a(o), range(1, 8) b(n) WHERE n <= 1 + hash(o, 'l') % 7",
        "ship_item AS SELECT inv_no, ln, CAST(hash(inv_no * 8 + ln, 'd') % 90 AS BIGINT) AS late "
        "FROM tpch.invoice_item WHERE hash(inv_no * 8 + ln, 'x') % 10 < 7",
        rows("work_order", 3000, 810_001, ln_no=drawn(list(range(1, 10)), "w", "BIGINT")),
    )
    assert "ship_item.inv_no+ln > invoice_item.inv_no+ln" in joined(found)
    assert [pair for pair in joined(found) if pair.endswith("> line.ln_no")] == [
        "work_order.ln_no > line.ln_no"
    ]


def test_a_number_said_of_a_thing_is_not_the_things_number():
    """Branches 2001 to 2060 and departments 10 to 90: the year a branch opened and a
    department's bonus in percent begin with the word their numbers are named by."""
    branches, tens = list(range(2001, 2061)), list(range(10, 100, 10))
    found = pairs(
        keyed("branch", "br_no", branches, "BIGINT"),
        keyed("department", "dpt_no", tens, "BIGINT"),
        rows(
            "sales",
            6000,
            7_000_001,
            br=drawn(branches, "a", "BIGINT"),
            snd_br=drawn(branches, "b", "BIGINT"),
            br_open_yr=drawn(branches[4:24], "c", "BIGINT"),
        ),
        rows(
            "emp",
            600,
            900_001,
            dpt=drawn(tens, "d", "BIGINT"),
            dpt_bonus_pct=drawn(tens[:6], "e", "BIGINT"),
        ),
    )
    assert joined(found) == {"sales.br > branch.br_no", "sales.snd_br > branch.br_no"}
    # By tens, a department and how many of something are written alike: kept to confirm.
    assert found["emp.dpt > department.dpt_no"][0] == "shared_domain"


def test_a_code_table_is_its_own_things_where_its_name_says_whose():
    """Reasons a machine stops and statuses an order has, three letters each: a product's
    reason and a payment's status hold them too, and only the machine's and the order's are
    theirs, the order's by its table where the column is called status alone."""
    found = pairs(
        keyed("machine_reason", "reason_cd", [*"ABCDEF"]),
        keyed("order_status", "status_code", [*"ABCDE"]),
        rows("stops", 300, 10_001, machine_reason=drawn([*"ABCD"], "a")),
        rows("shipments", 300, 20_001, product_reason=drawn([*"ABC"], "b")),
        rows("orders", 300, 30_001, status=drawn([*"ABCD"], "c")),
        rows("payments", 300, 40_001, payment_status=drawn([*"ABC"], "d")),
        rows("tickets", 300, 50_001, status=drawn([*"ABC"], "e")),
    )
    assert joined(found) == {
        "stops.machine_reason > machine_reason.reason_cd",
        "orders.status > order_status.status_code",
    }


@pytest.mark.parametrize(
    ("table", "column", "said"),
    [
        ("order_header", "status", True),
        ("sales_order", "status", True),
        ("order_history", "new_status", True),
        # Another table's status, or another thing's of the order's own.
        ("refund", "status", False),
        ("order_payment", "payment_status", False),
        ("order_event", "refund_status", False),
    ],
)
def test_a_table_called_by_the_thing_and_more_has_the_things_status(table, column, said):
    codes = ["NEW", "PAID", "PACK", "SHIP", "DONE", "CNCL"]
    found = pairs(
        keyed("order_status", "status_code", codes),
        rows("refund_note", 40, 10_001, memo="'note ' || i"),
        rows(table, 3000, 700_001, **{column: drawn(codes, "a")}),
    )
    pair = f"{table}.{column} > order_status.status_code"
    assert found[pair] == (JOIN if said else ("shared_domain", "link.low_cardinality_parent"))


@pytest.mark.parametrize("own", [False, True])
def test_a_code_tables_key_is_its_tables_own_where_the_table_is_called_so(own):
    """A payment's status by three letters every list of codes begins with: no order's, though
    the orders' are keyed by a status_code, and no table's of its own named otherwise."""
    letters = {
        "order_state_codes": ("status_code", "ABCDE"),
        "product_quality": ("grade_cd", "ABCD"),
    }
    if own:
        letters["payment_results"] = ("result_code", "ABCF")
    found = pairs(
        *(keyed(name, key, [*held]) for name, (key, held) in letters.items()),
        rows("payments", 300, 10_001, payment_status=drawn([*"ABC"], "p")),
        rows("members", 300, 20_001, member_grade=drawn([*"ABC"], "m")),
    )
    assert joined(found) == set()


@pytest.mark.parametrize("count", [10, 24])
def test_codes_a_name_does_not_say_are_kept_to_confirm(count):
    """A port's codes in columns named for the ends of a route: one table keys its rows by
    them, and still no name says the route's ends are ports. Of ten ports, a column named by
    their one word is kept to confirm as well."""
    ports = [f"P{letter}T" for letter in "ABCDEFGHIJKLMNOPQRSTUVWX"][:count]
    found = pairs(
        keyed("port", "prt_cd", ports),
        rows("route", 40, 101, end_a=drawn(ports, "a"), end_b=drawn(ports, "b")),
        rows(
            "sailing",
            2000,
            260_001,
            p_dep=drawn(ports, "c"),
            p_arr=drawn(ports, "d"),
            via_prt=drawn(ports, "e"),
        ),
    )
    named = "sailing.via_prt > port.prt_cd"
    assert found == {
        **{
            f"{child} > port.prt_cd": CODES_ALONE
            for child in ("route.end_a", "route.end_b", "sailing.p_dep", "sailing.p_arr")
        },
        named: JOIN if count > 20 else CODES_ALONE,
    }


@pytest.mark.parametrize(
    ("kind", "codes"),
    [("VARCHAR", ["A1", "A2", "B1", "B2", "C1", "C2"]), ("BIGINT", [10, 20, 30, 40, 99])],
)
def test_a_short_list_called_by_one_word_is_no_ones_by_that_word(kind, codes):
    """A grade table that says nothing of whose grades they are, and a module's statuses
    (fi_): a product's grade, a loan's, and another module's statuses hold the same codes."""
    found = pairs(
        keyed("tb_grade", "grd_cd", codes, kind),
        keyed("fi_status", "sts_cd", codes, kind),
        keyed("tb_region", "rgn_cd", [f"R{n:02}" for n in range(25)]),
        rows("tb_prd", 900, 300_001, qlt_grd=drawn(codes[:-1], "a", kind)),
        rows("tb_loan", 2000, 500_001, crdt_grd=drawn(codes[:-1], "b", kind)),
        rows("sd_order", 3000, 700_001, ord_sts=drawn(codes[:-1], "c", kind)),
        rows("hr_emp", 900, 100_001, emp_sts=drawn(codes[:-1], "d", kind)),
    )
    assert joined(found) == set()
    # Kept for a person to confirm.
    kept = {"tb_prd.qlt_grd > tb_grade.grd_cd", "sd_order.ord_sts > fi_status.sts_cd"}
    assert {found[pair][0] for pair in kept} == {"shared_domain"}


BRANCH, CHIEF = "sales_day.brn > branch.brn_no", "depot.main_cln > clnt.cln_no"


@pytest.mark.parametrize(
    ("special", "marks", "told"),
    [
        ([999], [], {BRANCH}),
        ([9999], [], {BRANCH}),
        ([99, 999, 9999], [], {BRANCH}),
        ([*range(901, 911)], [], {BRANCH, CHIEF}),
        # The clients fill their range still, to 99: no number of theirs tells anything.
        ([97, 98, 99], [], set()),
        # Written by a count as well, where it was not taken or is of none.
        ([999], [999], {BRANCH}),
        ([997, 998, 999], [997, 998, 999], {BRANCH}),
    ],
)
def test_a_number_past_the_run_of_a_list_makes_no_reference_of_a_count(special, marks, told):
    """Clients 1 to 60 and branches 1 to 25, and a number or a few for what is none of them,
    or those opened since: the clients a depot serves are still a count of them. The one it
    chiefly serves is a client, where it may be any of those opened since; a day's branch,
    whose number is a client's too, is told by its word. Hauliers begin past any count."""
    few = [*range(1, 13), 15, 19, 23]
    count = [*few, *marks]
    branches = [*range(1, 26), *special]
    found = pairs(
        keyed("clnt", "cln_no", [*range(1, 61), *special], "BIGINT"),
        keyed("branch", "brn_no", branches, "BIGINT"),
        keyed("haulier", "hlr_no", [*range(201, 231), *special[1:]], "BIGINT"),
        rows(
            "depot",
            600,
            9_001,
            n_cln=drawn(count, "a", "BIGINT"),
            vst_brn=drawn(count, "b", "BIGINT"),
            main_cln=drawn([*few, *special], "f", "BIGINT"),
        ),
        rows(
            "sales_day",
            900,
            100_001,
            new_cln=drawn(count, "c", "BIGINT"),
            brn=drawn(branches, "e", "BIGINT"),
        ),
        rows("trip", 900, 200_001, hlr=drawn(list(range(201, 231)), "d", "BIGINT")),
    )
    assert joined(found) == {"trip.hlr > haulier.hlr_no"} | told
    counts = ("depot.n_cln > clnt.cln_no", "sales_day.new_cln > clnt.cln_no")
    assert [found[pair] for pair in (*counts, "depot.vst_brn > branch.brn_no")] == [SHORT_NAME] * 3


def test_two_lists_numbered_alike_are_told_apart_by_the_word_a_column_says():
    """Vendors and vehicles, V0001 to V0400 both: every code is one of each, and the word of
    their keys says which (vhc), whatever stands before it (to_vnd)."""
    codes = [f"V{n:04}" for n in range(1, 401)]
    found = pairs(
        keyed("vendor", "vnd_cd", codes),
        keyed("vehicle", "vhc_id", codes),
        rows("invoice", 5000, 7_000_001, to_vnd=drawn(codes, "a"), ref=drawn(codes, "b")),
        rows("delivery", 5000, 8_000_001, vhc=drawn(codes, "c"), vnd=drawn(codes, "d")),
    )
    assert joined(found) == {
        "invoice.to_vnd > vendor.vnd_cd",
        "delivery.vhc > vehicle.vhc_id",
        "delivery.vnd > vendor.vnd_cd",
    }
    assert found["delivery.vnd > vehicle.vhc_id"][1] == "link.parent_named_elsewhere"


@pytest.mark.parametrize(
    ("column", "parts", "ports"), [("dep_prt", 1500, 40), ("req_prt", 40, 1500), ("prt", 400, 400)]
)
def test_a_short_word_of_two_lists_numbered_alike_is_asked_of(column, parts, ports):
    """Parts and ports, numbered P0001 on: a voyage's dep_prt is a port's number and a stock's
    req_prt a part's, and nothing of either name says so. The word is a part's key's (prt_no),
    and the port's key is named after its own table: each tells another, and none is picked."""
    codes = [f"P{n:04}" for n in range(1, 1501)]
    found = pairs(
        keyed("part", "prt_no", codes[:parts]),
        keyed("port", "port_no", codes[:ports]),
        rows("event", 3000, 8_000_001, **{column: drawn(codes[: min(parts, ports)], "a")}),
        rows("berth", 3000, 9_000_001, own_port=drawn(codes[:ports], "b")),
    )
    assert joined(found) == {"berth.own_port > port.port_no"}
    assert {found[f"event.{column} > {key}"][1] for key in ("part.prt_no", "port.port_no")} == {
        "link.parents_alike"
    }


@pytest.mark.parametrize("column", ["main_dept_cd", "to_dept"])
def test_a_word_that_is_not_short_for_the_other_list_tells_whose_a_code_is(column):
    """Channels keyed by channel_id and departments by dept_cd, both C0001 on: the channels'
    key is named after its table and the departments' is not, and dept is no channel."""
    codes = [f"C{n:04}" for n in range(1, 401)]
    found = pairs(
        keyed("channel", "channel_id", codes),
        keyed("department", "dept_cd", codes[:120]),
        rows("expense", 2500, 8_000_001, **{column: drawn(codes[:120], "a")}),
        rows("visit", 2500, 9_000_001, channel_id=drawn(codes, "b")),
    )
    assert joined(found) == {
        f"expense.{column} > department.dept_cd",
        "visit.channel_id > channel.channel_id",
    }
    assert found[f"expense.{column} > channel.channel_id"][1] == "link.parent_named_elsewhere"


def test_a_suggested_pair_that_could_not_be_measured_is_kept_as_failed():
    """Measured and not borne out, it is nothing; unread, it is an error to be seen."""
    suggestions = pytest.importorskip("core.analysis.link_suggestions")
    names = pytest.importorskip("core.analysis.link_short_names")

    def settled(status: str) -> int:
        rel = Relationship(
            child_table="d.trip",
            parent_table="d.port",
            pairs=[Pair(child="prt", parent="prt_cd")],
            evidence=[],
            status=status,
        )
        suggested = {("d.trip.prt", "d.port.prt_cd")}
        return len(suggestions.settle([rel], suggested, [], names.ShortNames([])))

    assert settled("failed") == settled("unmeasured") == 1
    assert settled("shared_domain") == 0


def test_the_pairs_suggested_are_measured_up_to_a_number(caplog):
    """Six tables keyed by the same twenty codes under one word, 100 columns named by it: 600
    pairs and the 30 of the six themselves, each a fan-out to read. How many are left out is
    said."""
    caplog.set_level("INFO", logger="core.analysis.link")
    codes = [f"K{letter}Q" for letter in "ABCDEFGHIJKLMNOPQRST"]
    kinds = ("port", "port_list", "port_area", "port_kind", "port_zone", "port_class")
    result = discovered(
        *(keyed(name, "prt_cd", codes) for name in kinds),
        *(
            rows(
                f"trip{table}",
                400,
                100_000 * (table + 1),
                **{f"r{table}{n}_prt": drawn(codes, f"{table}.{n}") for n in range(20)},
            )
            for table in range(5)
        ),
    )
    assert len(result.relationships) == 500
    said = [m.removeprefix("link.stage ") for m in caplog.messages if "link.stage " in m]
    [stage] = [line for m in said if (line := json.loads(m))["stage"] == "suggested"]
    assert (stage["suggested"], stage["left_out"]) == (500, 130)


def test_what_a_name_says_of_a_key():
    names = pytest.importorskip("core.analysis.link_short_names")
    keys = {
        ("ord_status", "sts_cd"),
        ("cust_status", "sts_cd"),
        ("vessel", "vsl_id"),
        ("contract", "ctr_no"),
        ("customer", "cust_no"),
        ("tb_port", "prt_cd"),
        ("tb_yard", "yd_cd"),
        ("tb_unit", "unit_cd"),
        ("vessel_spec", "vsl_no"),
        ("clnt", "cln_no"),
        ("clinic", "cln_id"),
    }
    schema = names.ShortNames((table, key, True) for table, key in keys)

    def says(child: str, parent: str) -> tuple[str, bool]:
        (child_table, name), (table, key) = child.split("."), parent.split(".")
        said, more = schema.says(
            SimpleNamespace(table=child_table, name=name, unique=(child_table, name) in keys),
            SimpleNamespace(table=table, name=key, unique=True),
        )
        return said.name, more

    # The key's word alone, or a role before it: its table's, being of that one word.
    assert says("sailing.vsl", "vessel.vsl_id") == ("WORD", False)
    assert says("sailing.old_vsl", "vessel.vsl_id") == ("WORD", False)
    # How the warehouse begins its tables' names is no word of theirs.
    assert says("sailing.dep_prt", "tb_port.prt_cd") == ("WORD", False)
    # More after it: a role (yd_in) or what is said of the thing.
    assert says("haul.yd_in", "tb_yard.yd_cd") == ("WORD", True)
    # A table of two words is said by both, whole or in short, or by the table the column is of.
    assert says("orders.ord_sts", "ord_status.sts_cd") == ("WHOLE", False)
    assert says("orders.sts", "ord_status.sts_cd") == ("NOTHING", False)
    assert says("ord.sts", "ord_status.sts_cd") == ("WHOLE", False)
    assert says("orders.ord_sts", "cust_status.sts_cd") == ("NOTHING", False)
    assert says("payment.pay_sts", "ord_status.sts_cd") == ("NOTHING", False)
    # A word some table's key is named by stands for that table (ctr: a contract), and says
    # nothing of another whose letters it has as well.
    assert says("bill.ctr_sts", "cust_status.sts_cd") == ("NOTHING", False)
    assert says("bill.amount", "vessel.vsl_id") == ("NOTHING", False)
    assert schema.unsaid(
        SimpleNamespace(table="payment", name="pay_sts", unique=False),
        SimpleNamespace(table="ord_status", name="sts_cd", unique=True),
    )
    # A table's own key says its own table's rows, another's where both are of one word.
    assert says("vessel_spec.vsl_no", "vessel.vsl_id") == ("WORD", False)
    assert says("clinic.cln_id", "clnt.cln_no") == ("NOTHING", False)
    assert says("depot.cln", "clnt.cln_no") == says("depot.cln", "clinic.cln_id")
