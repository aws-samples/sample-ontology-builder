"""What was read of relationships that reach one row (KnowledgeSnapshot.same_rows), through
all that rewrites the knowledge: another analysis, a source or a table removed, its ids
renamed, one person's view of it, the tables one question is of, a publication."""

import pytest
from test_same_rows import (
    BOOKING,
    BUYER,
    CODE,
    CUSTOMER,
    INVOICE,
    PARCEL,
    PAYER,
    REGION,
    changed,
    held_by_files,
    measured,
    parcels,
    world,
)

from core.knowledge.identifier_references import remap_references
from core.knowledge.merge import merge_source
from core.knowledge.model import SameRows
from core.knowledge.publication import requires_review
from core.knowledge.same_rows import VERSION
from core.knowledge.source_removal import without_source
from core.query.firewall import DataScope, visible
from core.query.linking import restricted
from core.query.plan.resolve_tables import relationships
from core.query.row_scope import RowScope

OTHER = SameRows(
    table="e.a", other_table="e.b", paths=[["x"], ["y"]], read=["1", "2"], rows=5, met=5, held="h"
)


def ways(known, start=INVOICE, goal=CUSTOMER):
    return len(relationships(known, start, goal))


def read(joins=(BUYER, PAYER, CODE)):
    known, rows = world(joins=joins)
    return measured(held_by_files(known), rows)


def test_an_analysis_of_the_source_reads_them_again_and_another_source_s_stand():
    known = read()
    known = known.model_copy(update={"same_rows": [*known.same_rows, OTHER]})
    fresh, _ = world()
    # `e.a` is no table of the source analysed, nor of the knowledge: its joins are gone.
    assert merge_source(known, fresh, "s").snapshot.same_rows == []
    # Another source is analysed: these stand, as far as their relationships do, and so does
    # that they were read.
    nothing = fresh.model_copy(update={"tables": [], "joins": []})
    merged = merge_source(known, nothing, "o").snapshot
    assert (merged.same_rows, merged.same_rows_read) == (known.same_rows[:1], {"s": VERSION})


def test_a_table_removed_takes_what_was_read_through_it():
    known, rows = parcels()
    known = measured(known, rows)
    assert ways(known, PARCEL) == 1
    without_booking, _ = without_source(known, "s", frozenset({BOOKING}))
    assert without_booking.same_rows == []
    assert ways(without_booking, PARCEL) == 1  # by the invoice alone
    without_region, _ = without_source(known, "s", frozenset({REGION}))
    assert without_region.same_rows == known.same_rows
    # What is left of the source was read; of a source that is gone nothing is said.
    assert without_region.same_rows_read == {"s": VERSION}
    gone, _ = without_source(known, "s")
    assert (gone.same_rows, gone.same_rows_read) == ([], {})


def test_the_ids_of_tables_and_joins_renamed_are_renamed_in_it():
    known, rows = parcels()
    known = measured(held_by_files(known), rows)
    tables = {t.id: f"x.{t.name}" for t in known.tables}
    joins = {j.id: f"join_{i:032x}" for i, j in enumerate(known.joins)}
    renamed = remap_references(known, tables, {"join": joins})
    [fact], [was] = renamed.same_rows, known.same_rows
    assert (fact.table, fact.other_table) == (tables[PARCEL], tables[CUSTOMER])
    assert fact.paths == [[joins[i] for i in path] for path in was.paths]
    # What they read is what it was: they are one relationship still.
    assert (fact.read, fact.held) == (was.read, was.held)
    assert ways(renamed, tables[PARCEL], tables[CUSTOMER]) == 1
    # Tables alone renamed: the joins keep their ids.
    [fact] = remap_references(known, tables).same_rows
    assert (fact.table, fact.paths) == (tables[PARCEL], was.paths)


def test_one_who_may_not_read_a_relationship_is_told_nothing_of_it():
    known = read()
    [fact] = known.same_rows
    assert fact.paths == [[BUYER], [CODE], [PAYER]]
    every = frozenset({INVOICE, CUSTOMER, REGION})
    # What is counted of rows, and what the files hold, is not theirs to see.
    view = visible(known, DataScope(tables=every))
    [seen] = view.same_rows
    assert (seen.paths, seen.rows, seen.met, seen.held) == (fact.paths, 0, 0, "")
    assert view.same_rows_read == {}
    kept = visible(known, DataScope(every, frozenset({f"{INVOICE}.payer"})))
    assert [f.paths for f in kept.same_rows] == [[[BUYER], [CODE]]]
    assert ways(kept) == 1
    assert "payer" not in kept.model_dump_json()
    # One left alone is said to be one with nothing.
    alone = visible(known, DataScope(every, frozenset({f"{INVOICE}.payer", f"{CUSTOMER}.code"})))
    assert alone.same_rows == []
    assert visible(known, DataScope(frozenset({INVOICE, REGION}))).same_rows == []


@pytest.mark.parametrize(
    ("table", "column", "told"),
    [
        # The booking a parcel is of may be of a kind they do not see: the customer is then
        # found by the invoice alone.
        (BOOKING, "kind", False),
        (INVOICE, "buyer_code", False),
        # With a customer kept from them go its invoices and its bookings.
        (CUSTOMER, "region", False),
        # A parcel kept from them is kept whichever way it is read.
        (PARCEL, "booking_day", True),
    ],
)
def test_rows_kept_from_one_on_the_way_part_what_is_one_for_who_reads_them_all(table, column, told):
    known, rows = parcels()
    known = measured(known, rows)
    rule = RowScope(values=frozenset({"sea"}), table=table, column=column)
    seen = visible(known, DataScope(frozenset(t.id for t in known.tables), rows=(rule,)))
    assert bool(seen.same_rows) is told
    assert ways(seen, PARCEL) == (1 if told else 2)


def test_rows_kept_from_one_at_either_end_leave_what_leads_straight_between_them_one():
    known = read()
    every = frozenset({INVOICE, CUSTOMER, REGION})
    for table, column in ((INVOICE, "buyer_code"), (CUSTOMER, "region")):
        rule = RowScope(values=frozenset({"r1"}), table=table, column=column)
        assert ways(visible(known, DataScope(every, rows=(rule,)))) == 1


def test_the_tables_a_question_is_of_carry_what_was_read_between_them():
    known, rows = parcels()
    known = measured(known, rows)
    assert restricted(known, [PARCEL, INVOICE, BOOKING, CUSTOMER]).same_rows == known.same_rows
    # The booking is not among them: the one relationship left is asked about by nobody.
    few = restricted(known, [PARCEL, INVOICE, CUSTOMER])
    assert (few.same_rows, ways(few, PARCEL)) == ([], 1)
    both = read()
    assert restricted(both, [INVOICE, CUSTOMER]).same_rows == both.same_rows


def test_a_publication_waits_for_no_one_over_what_was_counted():
    before, _ = world()
    after = read(joins=(BUYER, PAYER))
    assert after.same_rows and after.same_rows_read and after.table(INVOICE).files_digest
    assert not requires_review(before, after)
    assert not requires_review(after, before)
    # The relationships themselves are a person's to see.
    assert requires_review(before, changed(after, PAYER, pairs=[("payer", "code")]))
