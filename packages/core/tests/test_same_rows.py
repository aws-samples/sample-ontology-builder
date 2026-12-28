"""Relationships between two tables that reach one row from every row: read at publish
(knowledge/same_rows.py), then followed as one and said so, never asked about
(query/plan/same_rows.py). Whatever is not read so is asked about as before. Synthetic
tables only."""

import json
import random
from datetime import date
from itertools import combinations

import pytest
from test_query_semantics import _ran, column, loaded, snapshot, table
from trino_duckdb import to_duckdb

from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge import same_rows
from core.knowledge.model import (
    Concept,
    ConceptBinding,
    FamilyPartition,
    JoinKnowledge,
    KnowledgeSnapshot,
    SameRows,
)
from core.knowledge.same_rows import CARRIED, TIME_SPENT, VERSION, measure_same_rows, never_read
from core.query.document_calculation import catalog_text
from core.query.intent import catalog, fitted_catalog
from core.query.join_choice import nothing_to_choose
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.bound import ways
from core.query.plan.combined import combined_view
from core.query.plan.nodes import JoinN1, walk
from core.query.plan.render import derive_notes
from core.query.plan.resolve import _identity_path, resolve
from core.query.plan.resolve_tables import candidate_paths, join_path, nearest, relationships
from core.query.plan.same_rows import alike, as_read, reads
from core.query.plan.single import plan_single
from core.query.spec import Condition, Dimension, Measure, QuerySpec

INVOICE, CUSTOMER, REGION = "d.invoice", "d.customer", "d.region"
PARCEL, BOOKING = "d.parcel", "d.booking"
BUYER, PAYER, CODE = "buyer", "payer", "code"


def joined(ident, child, parent, *pairs, **more):
    return JoinKnowledge(
        id=ident,
        child_table=child,
        parent_table=parent,
        pairs=list(pairs),
        cardinality="N:1",
        inner_safe=True,
        **{"coverage": 1.0, "parent_unique": True, **more},
    )


def ident(name, kind="string", role="identifier"):
    return column(name, kind, role)


def world(joins=(BUYER, PAYER), customers=30):
    """Invoices each of a buyer, who also pays them, and the customers' regions."""
    invoice = table(
        INVOICE,
        [
            ident("id"),
            ident("buyer"),
            ident("payer"),
            ident("buyer_code"),
            column("amount", "bigint", "measure"),
        ],
        key_columns=["id"],
        label="invoice",
    )
    customer = table(
        CUSTOMER,
        [ident("id"), ident("code"), column("name", "string", "attribute"), ident("region")],
        role="dimension",
        key_columns=["id"],
        label="customer",
    )
    region = table(
        REGION,
        [ident("id"), column("name", "string", "attribute")],
        role="dimension",
        key_columns=["id"],
        label="region",
    )
    made = {
        BUYER: joined(BUYER, INVOICE, CUSTOMER, ("buyer", "id")),
        PAYER: joined(PAYER, INVOICE, CUSTOMER, ("payer", "id")),
        CODE: joined(CODE, INVOICE, CUSTOMER, ("buyer_code", "code")),
    }
    known = snapshot(
        [invoice, customer, region],
        [*(made[j] for j in joins), joined("region", CUSTOMER, REGION, ("region", "id"))],
    )
    rows = {
        INVOICE: [
            (f"i{i}", f"c{i % customers}", f"c{i % customers}", f"k{i % customers}", i)
            for i in range(60)
        ],
        CUSTOMER: [(f"c{i}", f"k{i}", f"name {i}", f"r{i % 25}") for i in range(customers)],
        REGION: [(f"r{i}", f"region {i}") for i in range(25)],
    }
    return known, rows


def filled(known, rows):
    """The tables with their rows, put in at once: these tests fill hundreds of them."""
    db = loaded(known, {})
    db.execute("SET threads = 1")
    for id_, held in rows.items():
        if held:
            marks = ", ".join(f"({', '.join('?' * len(held[0]))})" for _ in held)
            known_table = known.table(id_)
            db.execute(
                f'INSERT INTO "{known_table.database}"."{known_table.name}" VALUES {marks}',
                [v for row in held for v in row],
            )
    return db


def told(db, sql):
    """The query's columns and its rows, each value as the engine writes it."""
    result = db.execute(to_duckdb(sql))
    rows = [[None if v is None else str(v) for v in row] for row in result.fetchall()]
    return [c[0] for c in result.description], rows


def rows_of(known, rows, sql):
    """One query over the tables with their rows."""
    return told(filled(known, rows), sql)


def asked(known, rows, sent=None, scanned=100):
    """The warehouse as the publish asks it, each query's SQL kept in `sent`."""
    db = filled(known, rows)

    def within(_cap):
        def query(sql):
            if sent is not None:
                sent.append(sql)
            return QueryResult(*told(db, sql), scanned)

        return query

    return within


def measured(known, rows, **more):
    out, _ = measure_same_rows(known, asked(known, rows), 10**9, source_id="s", **more)
    return out


def outcomes(known, rows, **more):
    _, made = measure_same_rows(known, asked(known, rows), 10**9, source_id="s", **more)
    return [(r.table, r.other_table, r.outcome) for r in made]


def by(target=CUSTOMER, column_="name", **more):
    """The invoices of each customer (or of each one's region)."""
    return QuerySpec(
        answerable=True,
        measures=[Measure(table=INVOICE, aggregation="sum", column="amount", label="amount")],
        dimensions=[Dimension(table=target, column=column_, label="who", **more)],
        limit=1000,
    )


def refused(known, spec):
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, spec)
    return error.value.code


# ---- what is read -------------------------------------------------------------------------


def test_relationships_that_take_every_row_to_one_row_are_followed_as_one_and_said_to_be():
    known, rows = world()
    assert refused(known, by()) == "path.ambiguous"
    known = measured(known, rows)
    [fact] = known.same_rows
    assert (fact.table, fact.other_table, fact.rows, fact.met) == (INVOICE, CUSTOMER, 60, 60)
    assert fact.paths == [[BUYER], [PAYER]]
    planned = compile_plan(known, by())
    [said] = [n for n in planned.notes if n.code == "join.same_rows"]
    assert (said.params["table"], said.params["relationship"]) == (
        "customer",
        "invoice → customer(buyer)",
    )
    db = filled(known, rows)
    answers = [_ran(db, compile_plan(known, by(via=[one])).sql) for one in (BUYER, PAYER)]
    assert sorted(_ran(db, planned.sql)) == sorted(answers[0]) == sorted(answers[1])
    # A person's word for one of them is followed, and nothing is said of the others.
    assert not [n for n in compile_plan(known, by(via=[PAYER])).notes if n.code == "join.same_rows"]


def _only_the_payer_differs(rows):
    rows[INVOICE][7] = ("i7", "c7", "c8", "k7", 7)


def _only_the_buyer_is_found(rows):
    rows[INVOICE][7] = ("i7", "c7", "gone", "k7", 7)


def _the_payer_is_not_said(rows):
    rows[INVOICE][7] = ("i7", "c7", None, "k7", 7)


def _a_customer_twice(rows):
    rows[CUSTOMER].append(("c7", "k99", "another", "r1"))


@pytest.mark.parametrize(
    "change",
    [
        _only_the_payer_differs,
        _only_the_buyer_is_found,
        _the_payer_is_not_said,
        _a_customer_twice,
    ],
)
def test_one_row_they_part_at_leaves_them_two_and_asked_about(change):
    known, rows = world()
    change(rows)
    assert outcomes(known, rows) == [(INVOICE, CUSTOMER, "apart"), (INVOICE, REGION, "apart")]
    known = measured(known, rows)
    assert not known.same_rows
    assert refused(known, by()) == "path.ambiguous"


def test_a_row_none_of_them_finds_does_not_part_them():
    known, rows = world()
    rows[INVOICE] += [("i60", "gone", "lost", "", 1), ("i61", None, "lost", None, 2)]
    [fact] = measured(known, rows).same_rows
    assert (fact.rows, fact.met) == (62, 60)


def test_they_are_one_by_different_columns_of_the_other_table_too():
    known, rows = world(joins=(BUYER, CODE))
    known = measured(known, rows)
    assert known.same_rows[0].paths == [[BUYER], [CODE]]
    # The one through the customers' own key is followed, whatever its name.
    renamed = [j.model_copy(update={"id": {BUYER: "z"}.get(j.id, j.id)}) for j in known.joins]
    known = measured(known.model_copy(update={"joins": renamed, "same_rows": []}), rows)
    assert candidate_paths(known, INVOICE, CUSTOMER) == (("z",),)
    # A code two customers hold tells which of them no more.
    rows[CUSTOMER].append(("c30", "k3", "of the same code", "r1"))
    assert not measured(known, rows).same_rows


def test_of_three_the_two_that_are_one_are_told_from_the_third():
    known, rows = world(joins=(BUYER, PAYER, CODE))
    rows[INVOICE][7] = ("i7", "c7", "c8", "k7", 7)
    known = measured(known, rows)
    assert known.same_rows[0].paths == [[BUYER], [CODE]]
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, by())
    assert error.value.code == "path.ambiguous"
    assert json.loads(error.value.params["via_options"]) == [[BUYER], [PAYER]]
    # What the catalog says of the two tables is of every relationship between them, or nothing.
    assert nothing_to_choose(known) == {}


# ---- further apart ------------------------------------------------------------------------


def test_a_longer_way_that_parts_only_where_they_are_one_is_one_unread():
    known, rows = world()
    sent = []
    out, made = measure_same_rows(known, asked(known, rows, sent), 10**9, source_id="s")
    assert [(r.table, r.other_table) for r in made] == [(INVOICE, CUSTOMER)]
    assert len(sent) == 1
    assert refused(known, by(REGION)) == "path.ambiguous"
    planned = compile_plan(out, by(REGION))
    [said] = [n for n in planned.notes if n.code == "join.same_rows"]
    # It is the customer both reach the same row of: from there one relationship leads on.
    assert (said.params["table"], said.params["relationship"]) == (
        "customer",
        "invoice → customer(buyer)",
    )
    db = filled(out, rows)
    for one in (BUYER, PAYER):
        same = compile_plan(out, by(REGION, via=[one, "region"])).sql
        assert sorted(_ran(db, same)) == sorted(_ran(db, planned.sql))


def test_a_longer_way_is_read_where_the_closer_ones_part():
    known, rows = world()
    # Two customers of one region: which of them is meant changes the customer, not the region.
    rows[INVOICE][7] = ("i7", "c0", "c25", "k0", 7)
    known = measured(known, rows)
    [fact] = known.same_rows
    assert (fact.table, fact.other_table) == (INVOICE, REGION)
    assert fact.paths == [[BUYER, "region"], [PAYER, "region"]]
    assert refused(known, by()) == "path.ambiguous"
    assert compile_plan(known, by(REGION))


def parcels():
    """Parcels, each of an invoice and of a booking: both name the customer."""
    known, rows = world(joins=(BUYER,))
    parcel = table(
        PARCEL,
        [
            ident("id"),
            ident("invoice"),
            ident("booking"),
            ident("booking_day", "date", "time"),
            column("weight", "bigint", "measure"),
        ],
        key_columns=["id"],
    )
    booking = table(
        BOOKING,
        [ident("id"), ident("day", "date", "time"), ident("customer"), ident("kind")],
        key_columns=["id"],
    )
    known = known.model_copy(
        update={
            "tables": [*known.tables, parcel, booking],
            "joins": [
                *known.joins,
                joined("of_invoice", PARCEL, INVOICE, ("invoice", "id")),
                joined("of_booking", PARCEL, BOOKING, ("booking", "id")),
                joined("booked_by", BOOKING, CUSTOMER, ("customer", "id")),
            ],
        }
    )
    rows[PARCEL] = [(f"p{i}", f"i{i % 60}", f"b{i % 60}", "2026-01-01", i) for i in range(90)]
    rows[BOOKING] = [(f"b{i}", "2026-01-01", f"c{i % 30}", "sea") for i in range(60)]
    return known, rows


WEIGHED = QuerySpec(
    answerable=True,
    measures=[Measure(table=PARCEL, aggregation="sum", column="weight", label="weight")],
    dimensions=[Dimension(table=CUSTOMER, column="name", label="who")],
    limit=1000,
)


def test_ways_through_different_tables_are_read_row_by_row():
    known, rows = parcels()
    assert refused(known, WEIGHED) == "path.ambiguous"
    out = measured(known, rows)
    [fact] = out.same_rows
    assert fact.paths == [["booked_by", "of_booking"][::-1], ["of_invoice", BUYER]]
    assert (fact.rows, fact.met) == (90, 90)
    db = filled(out, rows)
    answers = [
        sorted(
            _ran(
                db,
                compile_plan(
                    out,
                    WEIGHED.model_copy(
                        update={
                            "dimensions": [
                                Dimension(table=CUSTOMER, column="name", label="who", via=via)
                            ]
                        }
                    ),
                ).sql,
            )
        )
        for via in ([], *fact.paths)
    ]
    assert answers[0] == answers[1] == answers[2]


@pytest.mark.parametrize(
    "change",
    [
        lambda rows: rows[BOOKING].__setitem__(4, ("b4", "2026-01-01", "c5", "sea")),
        lambda rows: rows[BOOKING].pop(),
        # A booking under a number another holds: a parcel of it would be counted twice.
        lambda rows: rows[BOOKING].append(("b4", "2026-01-01", "c4", "sea")),
        lambda rows: rows[BOOKING].append(("b4", "2026-01-01", None, "sea")),
    ],
)
def test_a_way_that_parts_at_a_table_on_it_is_another(change):
    known, rows = parcels()
    change(rows)
    out = measured(known, rows)
    assert not out.same_rows
    assert refused(out, WEIGHED) == "path.ambiguous"


# ---- what is not read ---------------------------------------------------------------------


def changed(known, name, **update):
    joins = [j.model_copy(update=update) if j.id == name else j for j in known.joins]
    return known.model_copy(update={"joins": joins})


def retabled(known, name, **update):
    tables = [t.model_copy(update=update) if t.id == name else t for t in known.tables]
    return known.model_copy(update={"tables": tables})


@pytest.mark.parametrize(
    "unread",
    [
        lambda k: changed(k, PAYER, parent_unique=False, parent_repeats=1),
        lambda k: changed(k, PAYER, aligned_on=("id", "id")),
        lambda k: retabled(k, CUSTOMER, temporal_partition_keys=["region"]),
        lambda k: retabled(k, CUSTOMER, latest_partition={"region": "r1"}),
        lambda k: changed(k, PAYER, pairs=[("amount", "id")]),
        lambda k: changed(k, PAYER, pairs=[("payer", "id"), ("gone", "code")]),
        # Two joins by one name: a path names its joins, so it cannot say which.
        lambda k: k.model_copy(
            update={"joins": [*k.joins, joined(PAYER, INVOICE, CUSTOMER, ("payer", "code"))]}
        ),
    ],
)
def test_where_the_columns_do_not_settle_the_row_nothing_is_read(unread):
    known, rows = world()
    known = unread(known)
    sent = []
    out, made = measure_same_rows(known, asked(known, rows, sent), 10**9, source_id="s")
    assert (sent, made, out.same_rows) == ([], [], [])


def test_relationships_that_meet_the_other_table_by_different_groups_are_not_compared():
    """Two code groups of one table: a row of the one is never a row of the other. What they
    both go on to is met alike, and is read."""
    known, rows = world()
    known = retabled(known, CUSTOMER, role="dictionary")
    known = changed(known, PAYER, parent_conditions=[("name", "x")])
    assert outcomes(known, rows) == [(INVOICE, REGION, "apart")]
    # Every customer of the group: the regions they are of are one, the customers asked about.
    rows[CUSTOMER] = [(ident_, code, "x", region) for ident_, code, _, region in rows[CUSTOMER]]
    out = measured(known, rows)
    assert [f.other_table for f in out.same_rows] == [REGION]
    assert refused(out, by()) == "path.ambiguous"


def test_a_code_group_is_met_as_the_plan_meets_it():
    known, rows = world()
    known = retabled(known, CUSTOMER, role="dictionary")
    under = [("name", "a")]
    known = changed(changed(known, BUYER, parent_conditions=under), PAYER, parent_conditions=under)
    # Each customer in two groups: the key repeats in the table, not in the group read.
    rows[CUSTOMER] = [
        (f"c{i}", f"{group}{i}", group, "r1") for i in range(30) for group in ("a", "b")
    ]
    [fact, *_] = measured(known, rows).same_rows
    assert (fact.other_table, fact.rows, fact.met) == (CUSTOMER, 60, 60)


def test_relationships_that_meet_some_of_a_table_s_rows_are_asked_about_as_before():
    """A key that is one row's only under a condition: rows of the others are found by neither
    relationship, which does not say the two are one. Nor is anything beyond such a table."""
    known, rows = world()
    rows[CUSTOMER] = [(ident_, code, name, "r1") for ident_, code, name, _ in rows[CUSTOMER]]
    under = [("region", "r1")]
    known = changed(changed(known, BUYER, parent_conditions=under), PAYER, parent_conditions=under)
    sent = []
    out, made = measure_same_rows(known, asked(known, rows, sent), 10**9, source_id="s")
    assert (sent, made, out.same_rows, out.same_rows_read) == ([], [], [], {})
    assert refused(out, by()) == refused(out, by(REGION)) == "path.ambiguous"
    # Read as a dictionary's group, and the table found to be none since.
    read = measured(retabled(known, CUSTOMER, role="dictionary"), rows)
    [fact] = read.same_rows
    assert compile_plan(read, by()) and compile_plan(read, by(REGION))
    since = retabled(read, CUSTOMER, role="dimension")
    assert refused(since, by()) == refused(since, by(REGION)) == "path.ambiguous"
    assert (len(as_read(read, fact)), as_read(since, fact)) == (2, [])


def test_what_leads_on_through_some_of_a_table_s_rows_is_asked_about_as_before():
    """The two are read as one, and go on alike to where only some rows are met."""
    known, rows = world()
    assert compile_plan(measured(known, rows), by(REGION))
    some = measured(changed(known, "region", parent_conditions=[("name", "region 1")]), rows)
    assert [f.other_table for f in some.same_rows] == [CUSTOMER]
    assert compile_plan(some, by()) and refused(some, by(REGION)) == "path.ambiguous"


def test_a_key_of_two_columns_is_met_by_both():
    known, rows = world()
    known = changed(known, BUYER, pairs=[("buyer", "id"), ("buyer_code", "code")])
    known = changed(known, PAYER, pairs=[("payer", "id"), ("buyer_code", "code")])
    assert len(measured(known, rows).same_rows) == 1
    # The one key alone would be met by another customer's row.
    rows[INVOICE][7] = ("i7", "c7", "c8", "k7", 7)
    assert not measured(known, rows).same_rows


@pytest.mark.parametrize(("customers", "kept"), [(20, True), (19, False)])
def test_few_rows_reached_may_agree_by_chance(customers, kept):
    known, rows = world(customers=customers)
    rows[REGION] = []
    out = measured(known, rows)
    assert bool(out.same_rows) is kept
    assert outcomes(known, rows)[0][2] == ("same" if kept else "same_rows.few")


def test_no_more_are_compared_than_a_question_offers():
    known, rows = world()
    more = [joined(f"j{i}", INVOICE, CUSTOMER, ("payer", "id")) for i in range(7)]
    known = known.model_copy(update={"joins": [*known.joins, *more]})
    assert outcomes(known, rows)[0] == (INVOICE, CUSTOMER, "same_rows.many")
    known = known.model_copy(update={"joins": known.joins[:-1]})
    assert outcomes(known, rows) == [(INVOICE, CUSTOMER, "same")]


def test_a_table_of_dated_partitions_is_read_only_where_all_of_them_fit():
    known, rows = world()
    known = retabled(
        retabled(known, CUSTOMER, partition_bytes=10),
        INVOICE,
        columns=[*known.table(INVOICE).columns, ident("day", "date", "time")],
        temporal_partition_keys=["day"],
        earliest_partition={"day": "2026-01-01"},
        latest_partition={"day": "2026-01-20"},
    )
    rows[INVOICE] = [(*row, f"2026-01-{1 + row[-1] % 20:02}") for row in rows[INVOICE]]
    # The size of a partition is not known: neither is what all of them hold.
    assert outcomes(known, rows)[0] == (INVOICE, CUSTOMER, "same_rows.over_bound")
    known = retabled(known, INVOICE, partition_bytes=7)
    # Twenty of them, and the customers once for each of the two relationships.
    for budget, outcome in (
        (20 * 7 + 2 * 10, "same"),
        (20 * 7 + 2 * 10 - 1, "same_rows.over_bound"),
    ):
        _, made = measure_same_rows(known, asked(known, rows), budget, source_id="s")
        assert made[0].outcome == outcome


def test_what_is_not_read_in_time_or_within_the_budget_is_asked_about():
    known, rows = world()
    out, made = measure_same_rows(
        known, asked(known, rows), 10**9, source_id="s", time_left=lambda: 0
    )
    assert [r.outcome for r in made] == [TIME_SPENT, TIME_SPENT]
    assert refused(out, by()) == "path.ambiguous"
    out, made = measure_same_rows(known, asked(known, rows), 0, source_id="s")
    assert {r.outcome for r in made} == {"same_rows.over_budget"}
    assert not out.same_rows


def test_a_query_the_engine_turned_away_leaves_them_asked_about():
    known, _ = world()

    def within(_cap):
        def query(_sql):
            raise QueryFailed("EXCEEDED_MEMORY_LIMIT", scanned_bytes=7)

        return query

    out, made = measure_same_rows(known, within, 10**9, source_id="s")
    assert [(r.outcome, r.scanned_bytes) for r in made] == [("same_rows.failed", 7)] * 2
    assert made[0].reason == "EXCEEDED_MEMORY_LIMIT"
    assert not out.same_rows


def test_an_empty_table_says_nothing_of_its_relationships():
    known, rows = world()
    rows[INVOICE] = []
    assert not measured(known, rows).same_rows


# ---- across rounds and versions -----------------------------------------------------------


def test_what_a_round_read_is_not_asked_again_and_what_it_cost_is_spent():
    known, rows = world()
    done, sent = {}, []
    first, _ = measure_same_rows(
        known, asked(known, rows, sent, scanned=60), 100, source_id="s", done=done
    )
    second, made = measure_same_rows(
        known, asked(known, rows, sent), 100, source_id="s", done=done, time_left=lambda: 0
    )
    assert len(sent) == 1
    assert second.same_rows == first.same_rows
    assert made[0].outcome == "same"
    # Other columns of the join are another read, within what is left.
    known = changed(known, PAYER, pairs=[("buyer_code", "code")])
    budgets = []

    def within(cap):
        budgets.append(cap)
        return asked(known, rows)(cap)

    measure_same_rows(known, within, 100, source_id="s", done=done)
    assert budgets == [40]


def held_by_files(known, changed_table=None):
    tables = [
        t.model_copy(update={"files_digest": f"{t.name}{'2' if t.id == changed_table else ''}"})
        for t in known.tables
    ]
    return known.model_copy(update={"tables": tables})


@pytest.mark.parametrize(
    ("now", "stands"),
    [
        (lambda k: k, True),
        (lambda k: held_by_files(k, INVOICE), False),
        (lambda k: held_by_files(k, CUSTOMER), False),
        # A table on none of their paths.
        (lambda k: held_by_files(k, REGION), True),
        (lambda k: retabled(k, CUSTOMER, files_digest=""), False),
        (lambda k: changed(k, PAYER, pairs=[("payer", "code")]), False),
        (lambda k: k.model_copy(update={"joins": [j for j in k.joins if j.id != PAYER]}), False),
    ],
)
def test_what_was_published_before_stands_unread_only_where_nothing_changed(now, stands):
    known, rows = world()
    before = measured(held_by_files(known), rows)
    fresh = now(held_by_files(known))
    out, made = measure_same_rows(
        fresh, asked(known, rows), 10**9, source_id="s", time_left=lambda: 0, previous=before
    )
    assert out.same_rows == (before.same_rows if stands else [])
    if made:
        said = [(r.outcome, r.reason) for r in made]
        assert said[0] == (("same", CARRIED) if stands else (TIME_SPENT, ""))


def test_what_stands_is_not_read_again_and_leaves_the_time_to_what_never_was():
    known, rows = world()
    known = held_by_files(known)
    before, sent = measured(known, rows), []
    out, made = measure_same_rows(
        known, asked(known, rows, sent), 10**9, source_id="s", previous=before
    )
    assert (sent, out.same_rows) == ([], before.same_rows)
    assert [(r.paths, r.rows, r.reason) for r in made] == [(2, 60, CARRIED)]
    # Its table's files changed: read again, and what is read now is what is known.
    _only_the_payer_differs(rows)
    now = held_by_files(known, INVOICE)
    out, _ = measure_same_rows(now, asked(now, rows, sent), 10**9, source_id="s", previous=before)
    assert (len(sent), out.same_rows) == (2, [])
    assert refused(out, by()) == "path.ambiguous"


def test_a_relationship_found_since_is_read_beside_those_that_stand():
    known, rows = world(joins=(BUYER, PAYER, CODE))
    known, sent = held_by_files(known), []
    fewer = known.model_copy(update={"joins": [j for j in known.joins if j.id != CODE]})
    before = measured(fewer, rows)
    out, _ = measure_same_rows(
        known, asked(known, rows, sent), 10**9, source_id="s", previous=before
    )
    assert len(sent) == 1
    assert [sorted(f.paths) for f in out.same_rows] == [[[BUYER], [CODE], [PAYER]]]
    # Not read for want of time, those that stood still do, and the one found since is asked about.
    out, made = measure_same_rows(
        known, asked(known, rows), 10**9, source_id="s", previous=before, time_left=lambda: 0
    )
    assert out.same_rows == before.same_rows
    assert (made[0].outcome, made[0].reason) == (TIME_SPENT, CARRIED)
    assert refused(out, by()) == "path.ambiguous"


@pytest.mark.parametrize(
    "now",
    [
        # The same files read as other types are other values.
        lambda k: retabled(
            k, CUSTOMER,
            columns=[c.model_copy(update={"type": "bigint"}) if c.name == "name" else c
                     for c in k.table(CUSTOMER).columns],
        ),
        # So is a way of reading them that has changed since.
        lambda k: k,
    ],
)  # fmt: skip
def test_files_read_another_way_are_read_again(now, monkeypatch):
    known, rows = world()
    known = held_by_files(known)
    before = measured(known, rows)
    if now(known) is known:
        monkeypatch.setattr("core.knowledge.same_rows.VERSION", "same-rows-v2")
    out, made = measure_same_rows(
        now(known), asked(known, rows), 10**9, source_id="s", previous=before, time_left=lambda: 0
    )
    assert (made[0].outcome, out.same_rows) == (TIME_SPENT, [])


def test_a_source_is_said_to_be_read_where_nothing_of_it_is_left_unread():
    known, rows = world()
    pairs = {"s": 2}  # an invoice's customer, and that customer's region
    assert never_read(known) == pairs
    out = measured(known, rows)
    assert (out.same_rows_read, never_read(out)) == ({"s": VERSION}, {})
    # Read and found to part is read: another read would say the same.
    _only_the_payer_differs(rows)
    apart = measured(known, rows)
    assert (apart.same_rows, never_read(apart)) == ([], {})
    # Not read in time, within the budget or by the engine is not.
    late = measured(out, rows, time_left=lambda: 0)
    assert (late.same_rows_read, never_read(late)) == ({}, pairs)
    over, _ = measure_same_rows(out, asked(known, rows), 0, source_id="s")
    assert never_read(over) == pairs
    # Of one read another way since, nothing is said, and of another source nothing is lost.
    earlier = out.model_copy(update={"same_rows_read": {"s": "same-rows-v0", "o": VERSION}})
    assert never_read(earlier) == {}  # what was found then still tells them to be one
    assert measured(earlier, rows).same_rows_read == {"s": VERSION, "o": VERSION}
    assert never_read(earlier.model_copy(update={"same_rows": []})) == pairs
    # One relationship between two tables is nothing to read.
    one, rows = world(joins=(BUYER,))
    assert (never_read(one), measured(one, rows).same_rows_read) == ({}, {})


def test_asked_to_read_again_every_pair_is_and_one_that_cannot_be_stands():
    known, rows = world()
    known = held_by_files(known)
    before, sent = measured(known, rows), []
    out, made = measure_same_rows(
        known, asked(known, rows, sent), 10**9, source_id="s", previous=before, again=True
    )
    assert (len(sent), out.same_rows, made[0].reason) == (1, before.same_rows, "")
    # Nothing left to read it with: what was read of the files it holds stands, said so.
    out, made = measure_same_rows(
        known, asked(known, rows), 0, source_id="s", previous=before, again=True
    )
    assert out.same_rows == before.same_rows
    assert [(r.outcome, r.reason) for r in made] == [("same_rows.over_budget", CARRIED)]
    # Read again and found to part, it stands no longer.
    _only_the_payer_differs(rows)
    out = measured(known, rows, previous=before, again=True)
    assert out.same_rows == []


def test_what_is_not_known_to_be_held_is_not_carried():
    known, rows = world()
    before = measured(known, rows)
    assert before.same_rows[0].held == ""
    out = measured(known, rows, previous=before, time_left=lambda: 0)
    assert not out.same_rows


def test_another_source_s_stand_as_they_were():
    known, rows = world()
    before = measured(known, rows)
    other = SameRows(
        table="e.a", other_table="e.b", paths=[["x"], ["y"]], read=["1", "2"], rows=5, met=5
    )
    before = before.model_copy(update={"same_rows": [*before.same_rows, other]})
    out = measured(before, rows, time_left=lambda: 0)
    assert out.same_rows == [other]
    # Tables of another source are none of this one's to read.
    elsewhere = known.model_copy(
        update={"tables": [t.model_copy(update={"source_id": "o"}) for t in known.tables]}
    )
    assert outcomes(elsewhere, rows) == []


# ---- once read ----------------------------------------------------------------------------


def test_a_relationship_found_or_changed_since_is_asked_about():
    known, rows = world()
    known = measured(known, rows)
    found = known.model_copy(
        update={"joins": [*known.joins, joined("new", INVOICE, CUSTOMER, ("buyer_code", "code"))]}
    )
    assert refused(found, by()) == "path.ambiguous"
    for update in (
        {"pairs": [("payer", "code")]},
        {"parent_conditions": [("name", "x")]},
        {"aligned_on": ("id", "id")},
    ):
        assert len(relationships(changed(known, PAYER, **update), INVOICE, CUSTOMER)) == 2
    # What is measured of it is no part of what it is.
    assert len(relationships(changed(known, PAYER, coverage=0.5), INVOICE, CUSTOMER)) == 1


def test_what_a_relationship_reads_is_stored_as_later_versions_find_it():
    """A stored fact stands by these words: another form would have every one read again."""
    buyer = joined(BUYER, INVOICE, CUSTOMER, ("buyer", "id"))
    grouped = joined("grouped", INVOICE, CUSTOMER, ("b", "b2"), ("a", "a2"))
    grouped = grouped.model_copy(
        update={"parent_conditions": [("kind", "k")], "aligned_on": ("day", "day")}
    )
    assert (reads([buyer]), reads([grouped])) == ("2b0f8f28203ac91e", "e13cd5074f7ddc70")


def test_a_fact_is_read_of_what_is_left_of_it():
    known, rows = world()
    known = measured(known, rows)
    [fact] = known.same_rows
    [buyer, payer] = [j for j in known.joins if j.parent_table == CUSTOMER]
    assert as_read(known, fact) == [(buyer,), (payer,)]
    # The other relationship is gone: what is left is one, as it was read.
    assert as_read(known.model_copy(update={"joins": [payer]}), fact) == [(payer,)]
    # One of which nothing says how it was read was not: they are two, and asked about.
    part = fact.model_copy(update={"read": fact.read[:1]})
    assert as_read(known, part) == [(buyer,)]
    cut = known.model_copy(update={"same_rows": [part]})
    assert len(relationships(cut, INVOICE, CUSTOMER)) == 2
    # A way of more joins is no other name of a shorter one.
    [region] = [j for j in known.joins if j.parent_table == REGION]
    with pytest.raises(ValueError):
        alike(known, (buyer,), (payer, region))


def test_paths_as_many_as_are_looked_for_are_never_told_to_be_one():
    known, rows = world()
    known = measured(known, rows)
    [fact] = known.same_rows
    more = [joined(f"j{i:02}", INVOICE, CUSTOMER, ("payer", "id")) for i in range(62)]
    every = [*known.joins, *more]
    paths = [[j.id] for j in every if j.parent_table == CUSTOMER]
    wide = fact.model_copy(
        update={"paths": paths, "read": [reads([j]) for j in every if [j.id] in paths]}
    )
    many = known.model_copy(update={"joins": every, "same_rows": [wide]})
    assert len(relationships(many, INVOICE, CUSTOMER)) == 64
    fewer = many.model_copy(update={"joins": every[:-1]})
    assert len(relationships(fewer, INVOICE, CUSTOMER)) == 1


def test_a_condition_reads_the_other_table_by_the_one_relationship_and_says_so_once():
    known, rows = world()
    known = measured(known, rows)
    spec = by(CUSTOMER).model_copy(
        update={
            "filters": [
                Condition(table=CUSTOMER, column="name", op="in", value=["name 1", "name 2"])
            ]
        }
    )
    planned = compile_plan(known, spec)
    assert sorted(_ran(filled(known, rows), planned.sql)) == [("name 1", 32), ("name 2", 34)]
    assert [n.code for n in planned.notes].count("join.same_rows") == 1


def test_a_code_of_another_table_s_rows_is_read_by_the_one_relationship_and_says_so():
    """The bookings of two customers, and their invoices: an invoice names its customer twice, as
    who bought and as who pays, and no booking."""
    known, rows = world()
    other, more = parcels()
    known = known.model_copy(
        update={
            "tables": [*known.tables, other.table(BOOKING)],
            "joins": [*known.joins, *(j for j in other.joins if j.child_table == BOOKING)],
        }
    )
    rows[BOOKING] = more[BOOKING]
    known = measured(known, rows)
    whose = Condition(table=BOOKING, column="customer", op="in", value=["c1", "c2"])
    booked = Measure(table=BOOKING, aggregation="count", label="bookings")
    spec = QuerySpec(answerable=True, measures=[booked, *by().measures], filters=[whose])
    planned = compile_plan(known, spec)
    # The bookings 1, 31 and 2, 32, and what the invoices of the same numbers come to.
    assert _ran(filled(known, rows), planned.sql) == [(4, 66)]
    [said] = [n for n in planned.notes if n.code == "join.same_rows"]
    assert said.params["relationship"] == "invoice → customer(buyer)"


def carried(known):
    """The relationship that carries the invoice's own identifier of the customer, if one does."""
    path = _identity_path(known, INVOICE, CUSTOMER)
    return path and [join.id for join in path]


def test_an_identifier_carried_by_one_of_them_is_carried():
    """The identifier of a customer held on the invoice: the relationship by its key carries it,
    the one by the code does not, and they are one."""
    known, rows = world(joins=(BUYER, CODE))
    concept = Concept(
        name="customer",
        label="customer",
        description="",
        bindings=[
            ConceptBinding(table=INVOICE, columns=["buyer"], aligned=True),
            ConceptBinding(table=CUSTOMER, columns=["id"], aligned=True, identity=True),
        ],
    )
    known = known.model_copy(update={"concepts": [concept]})
    assert carried(known) == [BUYER]
    assert carried(measured(known, rows)) == [BUYER]
    # Two that carry it are two unless they are one.
    known, rows = world()
    concept = concept.model_copy(
        update={
            "bindings": [
                *concept.bindings,
                ConceptBinding(table=INVOICE, columns=["payer"], aligned=True),
            ]
        }
    )
    known = known.model_copy(update={"concepts": [concept]})
    assert carried(known) is None
    known = measured(known, rows)
    assert carried(known) == [BUYER]
    # An identifier of another numbering is none of these, however the tables are joined.
    [held, target, also] = concept.bindings
    elsewhere = target.model_copy(update={"identity_scope": "elsewhere"})
    concept = concept.model_copy(update={"bindings": [held, elsewhere, also]})
    known = known.model_copy(update={"concepts": [concept]})
    assert carried(known) is None


def test_members_read_together_are_asked_about_together():
    """What was read of one member's rows is not said of the others'."""
    known, rows = world()
    known = measured(known, rows)
    twin = known.table(INVOICE).model_copy(update={"id": "d.invoice_2", "name": "invoice_2"})
    both = known.model_copy(
        update={
            "tables": [*known.tables, twin],
            "joins": [
                *known.joins,
                *(
                    j.model_copy(update={"id": f"{j.id}_2", "child_table": twin.id})
                    for j in known.joins
                    if j.child_table == INVOICE
                ),
            ],
            "partitioned_families": [
                FamilyPartition(members=[INVOICE, twin.id], key="id", shared=0)
            ],
        }
    )
    assert compile_plan(both, by())
    [fact] = known.same_rows
    other = fact.model_copy(update={"table": PARCEL})
    both = both.model_copy(update={"same_rows": [fact, other]})
    view, members = combined_view(both, by().model_copy(update={"combined": [INVOICE]}))
    assert set(members) == {INVOICE}
    # What was read of a table that is none of them stands.
    assert view.same_rows == [other]


def test_the_join_it_is_said_of_is_the_one_noted():
    known, rows = world()
    bound = resolve(measured(known, rows), by(), today=date(2026, 9, 27))
    plan = plan_single(bound)
    [join] = [n for n in walk(plan) if isinstance(n, JoinN1)]
    said = derive_notes(plan, bound)
    assert [n.code for n in said.notes].count("join.same_rows") == 1
    assert id(join) in said.noted


# ---- what a model is told -----------------------------------------------------------------


def test_the_catalog_says_between_which_tables_there_is_nothing_to_choose():
    known, rows = world()
    assert "joins_reach_same_row" not in catalog(known)
    before, known = known, measured(known, rows)
    shown = catalog(known)
    assert shown["joins_reach_same_row"] == {INVOICE: [CUSTOMER]}
    # Every relationship is still there to be named.
    assert [j["id"] for j in shown["joins"]] == [BUYER, PAYER, "region"]
    assert '"joins_reach_same_row": {"d.invoice": ["d.customer"]}' in fitted_catalog(known).text
    # As it is in the catalog a document's calculation is read onto.
    assert '"joins_reach_same_row": {"d.invoice": ["d.customer"]}' in catalog_text(known)
    assert "joins_reach_same_row" not in catalog_text(before)
    # One found since is not said of.
    since = known.model_copy(
        update={"joins": [*known.joins, joined("new", INVOICE, CUSTOMER, ("buyer_code", "code"))]}
    )
    assert "joins_reach_same_row" not in catalog(since)
    assert "joins_reach_same_row" not in catalog(changed(known, PAYER, pairs=[("payer", "code")]))


def test_the_joins_are_looked_through_once_however_many_were_read():
    """A large source's catalog is made for every question: the joins are not gone through
    again for each two tables of it."""
    known, rows = parcels()
    known = measured(known, rows)
    [fact] = known.same_rows

    class Joins(list):
        times = 0

        def __iter__(self):
            type(self).times += 1
            return super().__iter__()

    def looked_through(facts):
        Joins.times = 0
        held = known.model_copy(update={"same_rows": facts, "joins": Joins(known.joins)})
        assert nothing_to_choose(held) == {PARCEL: [CUSTOMER]}
        return Joins.times

    assert looked_through([fact]) == looked_through([fact] * 20)


def test_ways_through_other_tables_are_said_by_the_tables_they_lead_between():
    known, rows = parcels()
    assert nothing_to_choose(measured(known, rows)) == {PARCEL: [CUSTOMER]}


def test_the_nearest_ways_are_counted():
    known, _ = parcels()
    away = nearest(known)
    assert away[PARCEL] == {INVOICE: (1, 1), BOOKING: (1, 1), CUSTOMER: (2, 2), REGION: (3, 2)}
    assert away[INVOICE] == {CUSTOMER: (1, 1), REGION: (2, 1)}
    # A loop leads back to no table twice.
    looped = known.model_copy(
        update={"joins": [*known.joins, joined("first", CUSTOMER, INVOICE, ("id", "buyer"))]}
    )
    assert nearest(looped)[INVOICE] == {CUSTOMER: (1, 1), REGION: (2, 1)}
    # One the plan does not follow leads nowhere.
    assert INVOICE not in nearest(changed(known, BUYER, parent_unique=False))


# ---- held to every row, on many drawn worlds ----------------------------------------------


def _drawn(seed):
    """A table of a few keys, some repeated, missing or empty, and three relationships."""
    draw = random.Random(seed)
    keys = [f"c{i}" for i in range(draw.randint(1, 4))]
    known, rows = world(joins=(BUYER, PAYER, CODE), customers=4)
    codes = [f"k{k[1:]}" for k in keys]
    regions = [f"r{i}" for i in range(3)]
    rows[REGION] = [(r, r) for r in regions[: draw.randint(1, 3)]]
    rows[CUSTOMER] = [
        (key, draw.choice([code, code, code, None, "k0"]), key, draw.choice([*regions, None]))
        for key, code in zip(keys, codes, strict=True)
    ]
    if draw.random() < 0.3:
        rows[CUSTOMER].append((draw.choice(keys), "kx", "again", draw.choice(regions)))
    rows[INVOICE] = []
    alike = draw.random()
    for i in range(draw.randint(0, 5)):
        one = draw.choice([*keys, "gone", None])
        other = one if draw.random() < alike else draw.choice([*keys, "gone", None])
        code = None if one is None else f"k{one[1:]}" if draw.random() < alike else "k0"
        rows[INVOICE].append((f"i{i}", one, other, code, i))
    return known, rows


def _rows_reached(known, rows, chain, row):
    """The rows of the last table one row reaches, by reading the tables as lists: one by one."""
    at = [dict(zip((c.name for c in known.table(INVOICE).columns), row, strict=True))]
    for join in chain:
        names = [c.name for c in known.table(join.parent_table).columns]
        parents = [
            {**dict(zip(names, r, strict=True)), "#": i}
            for i, r in enumerate(rows[join.parent_table])
        ]
        at = [
            p
            for here in at
            for p in parents
            if all(here[c] is not None and here[c] == p[k] for c, k in join.pairs)
        ]
    return [p["#"] for p in at]


@pytest.mark.parametrize("block", range(8))
def test_what_is_told_to_be_one_is_so_of_every_row_and_what_is_not_is_not(block, monkeypatch):
    """However few rows they reach (LOW_CARDINALITY), so that a few rows part them often."""
    monkeypatch.setattr(same_rows, "LOW_CARDINALITY", 0)
    seen = {True: 0, False: 0}
    for seed in range(block * 25, block * 25 + 25):
        known, rows = _drawn(seed)
        out = measured(known, rows)
        for goal in (CUSTOMER, REGION):
            groups = relationships(out, INVOICE, goal)
            of = {tuple(j.id for j in c): n for n, group in enumerate(groups) for c in group}
            for one, other in combinations([c for group in groups for c in group], 2):
                reached = [
                    (_rows_reached(known, rows, one, r), _rows_reached(known, rows, other, r))
                    for r in rows[INVOICE]
                ]
                same = all(
                    a == b and _single(known, rows, one, other, r)
                    for (a, b), r in zip(reached, rows[INVOICE], strict=True)
                )
                told = of[tuple(j.id for j in one)] == of[tuple(j.id for j in other)]
                assert told == same, (seed, goal, one, other)
                seen[told] += 1
    assert min(seen.values()) > 10, seen


def _single(known, rows, one, other, row):
    """Whether no table on either way holds the key a row names it by twice."""
    return all(
        len(_rows_reached(known, rows, chain[:step], row)) < 2
        for chain in (one, other)
        for step in range(1, len(chain) + 1)
    )


def test_a_stored_fact_reads_back_and_an_older_knowledge_holds_none():
    known, rows = world()
    known = measured(held_by_files(known), rows)
    again = KnowledgeSnapshot.model_validate(json.loads(known.model_dump_json()))
    assert again.same_rows == known.same_rows
    assert again.same_rows[0].held
    bare, _ = world()
    assert "same_rows" not in json.loads(bare.model_dump_json())
    assert "files_digest" not in bare.table(INVOICE).model_dump()
    assert "held" not in measured(bare, rows).same_rows[0].model_dump()


def test_the_path_a_person_named_is_followed_as_they_named_it():
    known, rows = world()
    known = measured(known, rows)
    [named] = join_path(known, INVOICE, CUSTOMER, via=[PAYER])
    assert (named.id, named.evidence.one_of) == (PAYER, None)
    [step] = join_path(known, INVOICE, CUSTOMER)
    assert (step.id, step.evidence.one_of.relationship) == (BUYER, "invoice → customer(buyer)")
    # The one followed is of each of them, the one named of itself alone.
    assert ways((step,)) == ((step,), (named,))
    assert ways((named,)) == ((named,),)
