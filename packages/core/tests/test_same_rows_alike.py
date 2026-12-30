"""A reference that names none of several relationships that reach one row is of each of them
(query/plan/bound.ways), whichever the plan follows: the question counts what it would were
there one relationship alone, the things it shows are those its conditions keep, and the
answer says once which was followed and what says they are one. One that names its own is
followed as named. Synthetic tables only."""

import random
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from test_query_semantics import _ran, column
from test_same_rows import (
    BUYER,
    CODE,
    CUSTOMER,
    INVOICE,
    PARCEL,
    PAYER,
    REGION,
    WEIGHED,
    by,
    changed,
    filled,
    held_by_files,
    ident,
    joined,
    measured,
    parcels,
    retabled,
    table,
    world,
)

from core.knowledge.model import (
    Concept,
    ConceptBinding,
    JoinVerification,
    MetricKnowledge,
    SameRows,
)
from core.query.firewall import DataScope, visible
from core.query.join_choice import selected_notes
from core.query.notes import note
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.resolve_tables import join_path, relationships
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Dimension,
    Expression,
    InnerQuery,
    LabelBranch,
    Labels,
    Measure,
    Period,
    QuerySpec,
    Window,
)

VISIT = "d.visit"
READ_ON = date(2026, 9, 27)
AMOUNT = Measure(table=INVOICE, aggregation="sum", column="amount", label="amount")
VISITS = Measure(table=VISIT, aggregation="count", label="visits")


def visited(known, rows):
    """Each customer's visits too: a table no invoice leads to, and that leads to none."""
    visit = table(
        VISIT,
        [ident("id"), ident("customer"), column("minutes", "bigint", "measure")],
        key_columns=["id"],
        label="visit",
    )
    known = known.model_copy(
        update={
            "tables": [*known.tables, visit],
            "joins": [*known.joins, joined("visited_by", VISIT, CUSTOMER, ("customer", "id"))],
        }
    )
    rows[VISIT] = [(f"v{i}", f"c{i % 33}", i) for i in range(90)]
    return known, rows


def said(planned, code="join.same_rows"):
    return [n for n in planned.notes if n.code == code]


def answered(known, rows, spec):
    return sorted(_ran(filled(known, rows), compile_plan(known, spec).sql), key=str)


# ---- every one of the things asked, and the conditions on them ----------------------------


def listed():
    """The customers of `world` and ten more no invoice names, five of region r1 in all."""
    known, rows = world()
    rows[CUSTOMER] += [(f"c{i}", f"k{i}", f"name {i}", "r1") for i in range(30, 33)]
    rows[CUSTOMER] += [(f"c{i}", f"k{i}", f"name {i}", "r2") for i in range(33, 40)]
    return measured(known, rows), rows


OF_R1 = [("c1", 32), ("c26", 82), ("c30", 0), ("c31", 0), ("c32", 0)]


def every(breakdown, *filters, **more):
    return QuerySpec(
        answerable=True,
        measures=[AMOUNT],
        dimensions=[breakdown.model_copy(update={"fill": True})],
        filters=list(filters),
        limit=1000,
        **more,
    )


def customer(column_="id", *via):
    return Dimension(table=CUSTOMER, column=column_, label="customer", via=list(via))


def of_region(*via):
    return Condition(table=CUSTOMER, column="region", op="=", value="r1", via=list(via))


@pytest.mark.parametrize("named", [(), (BUYER,), (PAYER,)])
@pytest.mark.parametrize(
    "breakdown",
    [
        Dimension(table=INVOICE, column="buyer", label="customer"),
        Dimension(table=INVOICE, column="payer", label="customer"),
        customer("id"),
        customer("id", BUYER),
        customer("id", PAYER),
    ],
)
def test_a_condition_on_the_things_shown_keeps_them_by_whichever_it_is_read(breakdown, named):
    known, rows = listed()
    got = answered(known, rows, every(breakdown, of_region(*named)))
    of = (
        breakdown.via[0]
        if breakdown.via
        else {"buyer": BUYER, "payer": PAYER}.get(breakdown.column)
    )
    if of is None or not named or named == (of,):
        assert got == OF_R1
    else:
        # Each names another: the question tells two roles apart, and says of the invoices
        # which are counted, not of the customers which there are.
        assert (len(got), [r for r in got if r[1]]) == (40, OF_R1[:2])


def test_the_things_reached_past_where_they_meet_are_kept_so_too():
    """Every region, of a condition on the customers' own region."""
    known, rows = listed()
    region = Dimension(table=REGION, column="name", label="region")
    for named in ((), (BUYER, "region"), (PAYER, "region")):
        for of in ((), (BUYER,), (PAYER,)):
            breakdown = region.model_copy(update={"via": list(named)})
            apart = bool(named and of) and named[0] != of[0]
            got = answered(known, rows, every(breakdown, of_region(*of)))
            assert (len(got), dict(got)["region 1"]) == ((25 if apart else 1), 114)


def test_the_things_of_ways_through_other_tables_are_kept_by_either():
    """A parcel's customer by its invoice, or by its booking: a condition by none of them."""
    known, rows = parcels()
    rows[CUSTOMER] += [(f"c{i}", f"k{i}", f"name {i}", "r1") for i in range(30, 33)]
    known = measured(known, rows)
    [fact] = known.same_rows
    for via in ([], *fact.paths):
        [asked] = WEIGHED.dimensions
        asked = asked.model_copy(update={"via": via, "fill": True, "column": "id"})
        spec = WEIGHED.model_copy(update={"dimensions": [asked], "filters": [of_region()]})
        got = answered(known, rows, spec)
        assert [r[0] for r in got] == ["c1", "c26", "c30", "c31", "c32"]
        assert [r[1] for r in got if r[0] in ("c30", "c31", "c32")] == [0, 0, 0]


def test_one_column_s_joins_read_as_one_register_the_things_by_either():
    """The payer is joined to the customers by their id and, held the same, by their code."""
    known, rows = world(joins=(BUYER, PAYER))
    twice = joined("by_code", INVOICE, CUSTOMER, ("payer", "code"))
    known = known.model_copy(update={"joins": [*known.joins, twice]})
    rows[CUSTOMER] = [(i, i, name, region) for i, _, name, region in rows[CUSTOMER]]
    rows[CUSTOMER] += [(f"c{i}", f"c{i}", f"name {i}", "r1") for i in range(30, 33)]
    known = measured(known, rows)
    assert sorted(known.same_rows[0].paths) == [[BUYER], ["by_code"], [PAYER]]
    payer = Dimension(table=INVOICE, column="payer", label="customer")
    for named in ((), (PAYER,), ("by_code",)):
        assert answered(known, rows, every(payer, of_region(*named))) == OF_R1
    assert len(answered(known, rows, every(payer, of_region(BUYER)))) == 33


@pytest.mark.parametrize(("lost", "left"), [(PAYER, CODE), (CODE, PAYER)])
def test_the_things_are_kept_by_one_beside_another_no_reference_can_be_read_by(lost, left):
    """Of three, one is not as its measurement says: a reference that names it is refused, and
    one that names either of the others is of the one relationship still."""
    known, rows = world(joins=(BUYER, PAYER, CODE))
    rows[CUSTOMER] += [(f"c{i}", f"k{i}", f"name {i}", "r1") for i in range(30, 33)]
    known = measured(known, rows)
    proof = JoinVerification(
        project_id="another", source_id="s", signature="", measured_at=datetime.now(UTC)
    )
    known = changed(known, lost, verification=proof)
    assert refused(known, every(customer(), of_region(lost))) == "join.unverified_scope"
    for via in ((), (BUYER,), (left,)):
        assert answered(known, rows, every(customer(), of_region(*via))) == OF_R1


def test_two_breakdowns_are_of_the_things_both_may_be_read_by():
    known, rows = listed()
    names = customer("name")
    buyer = Dimension(table=INVOICE, column="buyer", label="buyer", fill=True)
    # The buyer and the customer's name, by none named: each customer with its name.
    for via in ((), (BUYER,)):
        beside = names.model_copy(update={"via": list(via)})
        spec = every(buyer, of_region()).model_copy(update={"dimensions": [buyer, beside]})
        got = answered(known, rows, spec)
        assert [(r[0], r[1]) for r in got] == [(c, f"name {c[1:]}") for c, _ in OF_R1]
    # The payer's name beside the buyer is another role's: which a customer of no invoice
    # has is not known.
    payer = names.model_copy(update={"via": [PAYER]})
    apart = every(buyer).model_copy(update={"dimensions": [buyer, payer]})
    assert refused(known, apart) == "plan.unplanned"
    # So are two lists asked of two roles; of one, each is asked of it.
    both = [buyer, names.model_copy(update={"fill": True})]
    spec = every(buyer).model_copy(update={"dimensions": both})
    assert len(answered(known, rows, spec)) == 40
    both[1] = both[1].model_copy(update={"via": [PAYER]})
    assert refused(known, every(buyer).model_copy(update={"dimensions": both})) == "plan.unplanned"


@pytest.mark.parametrize(("via", "followed"), [((), BUYER), ((BUYER,), BUYER), ((PAYER,), PAYER)])
def test_which_of_the_things_the_counted_rows_name_is_told_by_the_one_followed(via, followed):
    """Of the relationships that reach one row, a question of who was ever named (query/
    roster_kinds.py) is asked by the one the answer is read by, once."""
    known, _ = listed()
    roster = compile_plan(known, every(customer("name", *via))).bound.roster
    assert [[j.id for j in way] for way in roster.named_by] == [[followed]]


def refused(known, spec):
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, spec)
    return error.value.code


def test_a_name_asked_beside_its_key_is_shown_once_whichever_names_a_relationship():
    known, rows = world()
    key = {"key_columns": ["id"], "key_verified": True}
    known = measured(retabled(known, CUSTOMER, **key), rows)
    asked = by(CUSTOMER, "id").model_copy(
        update={"dimensions": [customer("id", BUYER), customer("name")]}
    )
    named = asked.model_copy(update={"dimensions": [customer("id"), customer("name", PAYER)]})
    one = by(CUSTOMER, "id").model_copy(update={"dimensions": [customer("id"), customer("name")]})
    assert {len(r) for spec in (asked, named, one) for r in answered(known, rows, spec)} == {3}


# ---- the name shown beside a column that names one ----------------------------------------


def called(known, *others):
    """The customers called by their name, shown beside each column that names one."""
    for table_ in (CUSTOMER, *others):
        known = retabled(known, table_, names={"id": "name"})
    return known


def of_names(*via):
    return Condition(
        table=CUSTOMER, column="name", op="in", value=["name 1", "name 26"], via=list(via)
    )


def beside(role, *dimensions, filters=()):
    own = Dimension(table=INVOICE, column=role, label=role)
    return by().model_copy(
        update={"dimensions": [own, *dimensions], "filters": list(filters), "limit": 1000}
    )


@pytest.mark.parametrize("role", [BUYER, PAYER])
def test_the_name_beside_a_role_is_that_role_s_whichever_the_others_are_read_by(role):
    """The customers' name beside the payer is the payer's; a condition or a breakdown of the
    customers by none named is read by the buyer. Read as one path to them, the plan was said
    to be broken, where the question had been asked back before the analysis read the two."""
    known, rows = world()
    known = called(known)
    region = customer("region")
    assert refused(known, beside(role, filters=[of_names()])) == "path.ambiguous"
    known = measured(known, rows)
    asked = beside(role, filters=[of_names()])
    assert answered(known, rows, asked) == [("c1", "name 1", 32), ("c26", "name 26", 82)]
    assert len(said(compile_plan(known, asked))) == 1
    each = answered(known, rows, beside(role, region))
    assert sorted(each) == sorted(
        (f"c{i}", f"name {i}", f"r{i % 25}", 2 * i + 30) for i in range(30)
    )


@pytest.mark.parametrize("role", [BUYER, PAYER])
def test_every_customer_of_a_role_is_named_too(role):
    known, rows = listed()
    own = Dimension(table=INVOICE, column=role, label="customer")
    got = answered(called(known), rows, every(own, of_region()))
    assert got == [(c, f"name {c[1:]}", n) for c, n in OF_R1]


@pytest.mark.parametrize("read", [False, True])
def test_two_roles_beside_each_other_are_each_named_by_their_own(read):
    """By the payer and by the buyer: a breakdown of the two is no question of which."""
    known, rows = world()
    rows[INVOICE][7] = ("i7", "c7", "c8" if not read else "c7", "k7", 7)
    known = called(known)
    known = measured(known, rows)
    assert bool(known.same_rows) is read
    got = answered(known, rows, beside(BUYER, Dimension(table=INVOICE, column=PAYER, label="p")))
    assert all((r[1], r[3]) == (f"name {r[0][1:]}", f"name {r[2][1:]}") for r in got)
    assert (("c7", "name 7", "c8", "name 8", 7) in got) is not read
    assert sum(r[4] for r in got) == sum(range(60))


def test_the_name_beside_a_column_of_a_table_reached_is_that_column_s():
    """Customers of a home region and of a tax region that are one, by the tax region."""
    known, rows = world(joins=(BUYER,))
    held = [*known.table(CUSTOMER).columns, ident("tax_region")]
    known = called(retabled(known, CUSTOMER, columns=held), REGION)
    tax = joined("tax", CUSTOMER, REGION, ("tax_region", "id"))
    known = known.model_copy(update={"joins": [*known.joins, tax]})
    rows[CUSTOMER] = [(*row, row[3]) for row in rows[CUSTOMER]]
    asked = by().model_copy(
        update={
            "dimensions": [customer("tax_region")],
            "filters": [Condition(table=REGION, column="name", op="=", value="region 1")],
        }
    )
    assert refused(known, asked) == "path.ambiguous"
    known = measured(known, rows)
    assert answered(known, rows, asked) == [("r1", "region 1", 114)]


def test_a_class_of_the_names_does_not_take_the_name_s_place():
    """By customer and by whether it is one of two names: a class of a name is not the name."""
    known, rows = world()
    known = measured(called(known), rows)
    two = LabelBranch(when=of_names(), label="one of the two")
    of_two = Dimension(
        table=INVOICE, label="class", labels=Labels(branches=[two], otherwise="another")
    )
    spec = by().model_copy(update={"dimensions": [customer(), of_two]})
    got = {row[0]: row[1:] for row in answered(known, rows, spec)}
    assert len(got) == 30
    assert got["c1"] == ("name 1", "one of the two", 32) and got["c2"] == ("name 2", "another", 34)


# ---- the relationship followed is said ----------------------------------------------------


def told_on(**more):
    known, rows = world()
    return measured(known, rows, read_on=READ_ON, **more), rows


def test_the_note_says_what_the_analysis_read_and_when():
    known, _ = told_on()
    [told] = said(compile_plan(known, by()))
    assert told == note(
        "join.same_rows",
        table="customer",
        relationship="invoice → customer(buyer)",
        when=note("same_rows.on", day="2026-09-27"),
        seen=note("same_rows.counted", table="invoice", n=60),
    )
    assert told.text == (
        "customer에 이르는 관계가 여럿이지만, 2026-09-27 분석에서 연결된 invoice 60행이 각각 "
        "어느 관계로 읽어도 같은 customer에 연결되어 invoice → customer(buyer) 관계로 "
        "읽었습니다. 그 뒤에 들어온 행은 확인하지 않았습니다."
    )


def test_the_rows_read_are_said_by_what_their_table_is_called():
    known, _ = told_on()
    [told] = said(compile_plan(retabled(known, INVOICE, label="청구서"), by()))
    assert told.params["seen"] == note("same_rows.counted", table="청구서", n=60)
    [told] = said(compile_plan(retabled(known, INVOICE, label=""), by()))
    assert told.params["seen"] == note("same_rows.counted", table="invoice", n=60)


def test_only_the_rows_that_reach_one_are_counted():
    known, rows = world()
    rows[INVOICE][7] = ("i7", None, None, "k7", 7)
    [told] = said(compile_plan(measured(known, rows, read_on=READ_ON), by()))
    assert told.params["seen"] == note("same_rows.counted", table="invoice", n=59)


def test_one_kept_to_part_of_the_data_is_told_no_number():
    known, _ = told_on()
    view = visible(known, DataScope(tables=frozenset({INVOICE, CUSTOMER, REGION})))
    [told] = said(compile_plan(view, by()))
    assert told.params["seen"] == note("same_rows.uncounted")
    assert told.params["when"] == note("same_rows.on", day="2026-09-27")
    # Nor that each row read reached one, which is not known without them.
    assert "60" not in told.text and "연결된 행이 각각" in told.text


def test_a_day_not_known_is_not_said():
    known, _ = told_on()
    [fact] = known.same_rows
    older = known.model_copy(update={"same_rows": [fact.model_copy(update={"read_on": None})]})
    [told] = said(compile_plan(older, by()))
    assert told.params["when"] == note("same_rows.undated")


def test_what_several_reads_tell_together_is_said_by_the_first_day_and_by_no_count():
    """The buyer and the payer were read as one, and later the payer and the code: what was
    counted of either is not of all three."""
    known, rows = world(joins=(BUYER, PAYER, CODE))
    [fact] = measured(known, rows, read_on=READ_ON).same_rows
    of = dict(zip((path[0] for path in fact.paths), fact.read, strict=True))

    def told_of(day, *ids):
        update = {"paths": [[i] for i in ids], "read": [of[i] for i in ids], "read_on": day}
        return fact.model_copy(update=update)

    later = told_of(date(2026, 9, 30), PAYER, CODE)
    known = known.model_copy(update={"same_rows": [later, told_of(READ_ON, BUYER, PAYER)]})
    [told] = said(compile_plan(known, by()))
    assert told.params["when"] == note("same_rows.on", day="2026-09-27")
    assert told.params["seen"] == note("same_rows.uncounted")
    # Any of the three is of the one relationship.
    assert len(relationships(known, INVOICE, CUSTOMER)) == 1


def test_rows_of_one_region_and_not_of_one_customer_are_said_to_be_of_one_region():
    known, rows = world()
    # Two customers of one region: the buyer's and the payer's.
    rows[INVOICE][7] = ("i7", "c0", "c25", "k0", 7)
    known = measured(known, rows, read_on=READ_ON)
    [told] = said(compile_plan(known, by(REGION)))
    assert told.params["table"] == "region"
    assert told.params["relationship"] == "invoice → customer(buyer) → region(region)"


def test_beside_a_reference_that_names_its_own_the_followed_one_is_said_still():
    """Read by the one the other names, the table is joined once: what the first says of it
    is not lost."""
    known, _ = told_on()
    for named, first in ((BUYER, True), (BUYER, False), (PAYER, True), (PAYER, False)):
        beside = [customer("id", named), customer("name")]
        spec = by().model_copy(update={"dimensions": beside if first else beside[::-1]})
        assert len(said(compile_plan(known, spec))) == 1
    both = by().model_copy(update={"dimensions": [customer("id", BUYER), customer("name", BUYER)]})
    assert said(compile_plan(known, both)) == []


# ---- figures of several tables ------------------------------------------------------------


def side_by_side(*dimensions, measures=(AMOUNT, VISITS), filters=()):
    return QuerySpec(
        answerable=True,
        measures=list(measures),
        dimensions=list(dimensions),
        filters=list(filters),
        limit=1000,
    )


@pytest.mark.parametrize(
    "dimension",
    [
        # The invoices are read by the parent both tables name.
        Dimension(table=VISIT, column="customer", label="who"),
        Dimension(table=CUSTOMER, column="name", label="who"),
        Dimension(table=REGION, column="name", label="who"),
    ],
)
def test_figures_of_two_tables_side_by_side_say_it_too(dimension):
    known, rows = visited(*world())
    assert refused(known, side_by_side(dimension)) == "path.ambiguous"
    known = measured(known, rows, read_on=READ_ON)
    planned = compile_plan(known, side_by_side(dimension))
    [told] = said(planned)
    assert told.params["relationship"] == "invoice → customer(buyer)"
    assert told.params["seen"] == note("same_rows.counted", table="invoice", n=60)
    # The question named none: nothing is said to have been chosen.
    assert selected_notes(known, side_by_side(dimension)) == []


def test_a_condition_on_figures_of_two_tables_says_it_once_with_the_breakdown():
    known, rows = visited(*world())
    known = measured(known, rows)
    who = Dimension(table=CUSTOMER, column="name", label="who")
    asked = Condition(table=CUSTOMER, column="name", op="in", value=["name 1", "name 2"])
    planned = compile_plan(known, side_by_side(who, filters=[asked]))
    assert len(said(planned)) == 1
    got = sorted(_ran(filled(known, rows), planned.sql), key=str)
    assert got == [("name 1", 32, 3), ("name 2", 34, 3)]
    # The condition alone.
    assert len(said(compile_plan(known, side_by_side(filters=[asked])))) == 1


def test_a_condition_on_what_the_other_table_calls_it_says_it_too():
    """The visits' own customer is no column of the invoices: they are kept by the customer both
    tables name, read by the one followed."""
    known, rows = visited(*world())
    asked = Condition(table=VISIT, column="customer", op="in", value=["c1", "c2"])
    assert refused(known, side_by_side(filters=[asked])) == "path.ambiguous"
    known = measured(known, rows)
    planned = compile_plan(known, side_by_side(filters=[asked]))
    [told] = said(planned)
    assert told.params["relationship"] == "invoice → customer(buyer)"
    assert _ran(filled(known, rows), planned.sql) == [(66, 6)]
    assert selected_notes(known, side_by_side(filters=[asked])) == []


def test_a_tree_and_labels_of_figures_of_two_tables_say_it_too():
    known, rows = visited(*world())
    known = measured(known, rows)
    named = Condition(table=CUSTOMER, column="name", op="in", value=["name 1", "name 2"])
    either = ConditionTree(any_of=[named, Condition(table=CUSTOMER, column="name", op="is null")])
    ours = Labels(branches=[LabelBranch(when=named, label="ours")], otherwise="others")
    whose = Dimension(table=CUSTOMER, label="whose", labels=ours)
    of_two = {"c1", "c2"}
    billed = sum(row[4] for row in rows[INVOICE] if row[1] in of_two)
    came = sum(row[1] in of_two for row in rows[VISIT])
    # A visit of a customer the table does not list has no name.
    unlisted = {row[1] for row in rows[VISIT]} - {row[0] for row in rows[CUSTOMER]}
    unnamed = sum(row[1] in unlisted for row in rows[VISIT])
    for spec, visits in (
        (side_by_side(filters=[either]), came + unnamed),
        (side_by_side(whose), came),
    ):
        planned = compile_plan(known, spec)
        [told] = said(planned)
        assert told.params["relationship"] == "invoice → customer(buyer)"
        assert (billed, visits) in [row[-2:] for row in _ran(filled(known, rows), planned.sql)]


def test_what_the_other_table_calls_it_is_not_followed_unsaid_in_a_tree_or_labels():
    """The invoices are kept by the customer both tables name: which relationship that is by, is
    said of a condition on the column, not yet of one inside a tree or labels."""
    known, rows = visited(*world())
    known = measured(known, rows)
    asked = Condition(table=VISIT, column="customer", op="in", value=["c1", "c2"])
    none = Condition(table=VISIT, column="customer", op="is null")
    either = ConditionTree(any_of=[asked, none])
    ours = Labels(branches=[LabelBranch(when=asked, label="ours")], otherwise="others")
    who = Dimension(table=VISIT, column="customer", label="who")
    whose = Dimension(table=VISIT, label="whose", labels=ours)
    for spec, field in (
        (side_by_side(filters=[either]), "filters[0]"),
        (side_by_side(filters=[asked, either]), "filters[1]"),
        (side_by_side(whose), "dimensions[0].labels"),
        (side_by_side(who, whose), "dimensions[1].labels"),
    ):
        with pytest.raises(PlanRefusal) as error:
            compile_plan(known, spec)
        assert (error.value.code, error.value.params) == ("plan.unplanned", {"field": field})


def test_what_two_tables_name_alike_is_asked_about_by_the_way_to_each():
    """The visits' region is a region's and an area's, and the invoices lead to both: which of
    them they are read by is asked, each by the tables and the columns it goes through."""
    known, _ = visited(*world(joins=(BUYER,)))
    area = known.table(REGION).model_copy(update={"id": "d.area", "name": "area", "label": "area"})
    held = {t: [*known.table(t).columns, ident(c)] for t, c in ((VISIT, "at"), (INVOICE, "area"))}
    known = known.model_copy(update={"tables": [*known.tables, area]})
    for table_, columns in held.items():
        known = retabled(known, table_, columns=columns)
    more = [
        joined("at_region", VISIT, REGION, ("at", "id")),
        joined("at_area", VISIT, area.id, ("at", "id")),
        joined("sold_in", INVOICE, area.id, ("area", "id")),
    ]
    known = known.model_copy(update={"joins": [*known.joins, *more]})
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, side_by_side(Dimension(table=VISIT, column="at", label="where")))
    refusal = error.value
    ways = "invoice → customer(buyer) → region(region), invoice → area(area)"
    assert (refusal.code, refusal.params["routes"]) == ("path.ambiguous", ways)
    assert ways in refusal.text
    assert refusal.params["chains"] == "buyer → region, sold_in"


def of_two_spans(*dimensions):
    """Of the invoices of two weeks and of the two before them, each of its own days."""
    start, end = (READ_ON + timedelta(days=days) for days in (14, 27))
    before = AMOUNT.model_copy(update={"label": "before", "period_shift": "previous"})
    spec = side_by_side(*dimensions, measures=(AMOUNT, before))
    return spec.model_copy(update={"period": Period(start=start, end=end)})


def test_a_relationship_named_is_followed_in_each_part():
    """By the region of the payer, who is never the buyer here."""
    known, rows = busy()
    rows[INVOICE] = [(*r[:2], f"c{(i + 1) % 30}", *r[3:]) for i, r in enumerate(rows[INVOICE])]
    region_of = {row[0]: row[3] for row in rows[CUSTOMER]}
    expected = defaultdict(lambda: [0, 0])
    for _, _, payer, _, amount, issued_on in rows[INVOICE]:
        if (days := (issued_on - READ_ON).days) < 28:
            expected[region_of[payer]][days < 14] += amount
    asked = of_two_spans(customer("region", PAYER))
    got = {row[0]: [n or 0 for n in row[1:]] for row in answered(known, rows, asked)}
    assert got == expected


def test_a_name_asked_beside_its_key_is_shown_once_in_figures_of_two_spans_too():
    known, rows = busy()
    known = measured(known, rows)
    who = Dimension(table=VISIT, column="customer", label="who")
    got = answered(known, rows, of_two_spans(who, customer("name", PAYER)))
    assert {len(row) for row in got} == {4}
    assert all(row[1] == f"name {row[0][1:]}" for row in got)


@pytest.mark.parametrize("carrying", [("buyer", "payer"), ("payer", "buyer")])
def test_of_three_the_two_that_carry_the_identifier_are_followed_and_said(carrying):
    """The customer's identifier is carried by the buyer and by the payer, which are one, and
    not by the code, which parts from them. The same one is followed whichever of the two the
    concept lists first."""
    known, rows = visited(*world(joins=(BUYER, PAYER, CODE)))
    rows[INVOICE][7] = ("i7", "c7", "c7", "k8", 7)
    held = [(INVOICE, c) for c in carrying] + [(CUSTOMER, "id"), (VISIT, "customer")]
    bound = [ConceptBinding(table=t, columns=[c], identity=t == CUSTOMER) for t, c in held]
    concept = Concept(name="customer", label="customer", bindings=bound)
    known = known.model_copy(update={"concepts": [concept]})
    who = Dimension(table=CUSTOMER, column="name", label="who")
    assert refused(known, side_by_side(who)) == "path.ambiguous"
    known = measured(known, rows)
    [fact] = [f for f in known.same_rows if f.other_table == CUSTOMER]
    assert fact.paths == [[BUYER], [PAYER]]
    [told] = said(compile_plan(known, side_by_side(who)))
    assert told.params["relationship"] == "invoice → customer(buyer)"


# ---- which one is followed ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("columns", "followed"),
    [
        # Named as the customers are, though the other's join comes first by its id.
        ({"a": "agent_id", "b": "customer_id"}, "b"),
        ({"a": "customer_ref", "b": "agent_ref"}, "a"),
        # By neither name: the first by its id, the same one every time.
        ({"a": "agent", "b": "bearer"}, "a"),
        ({"b": "agent", "a": "bearer"}, "a"),
    ],
)
def test_the_one_named_as_the_other_table_is_is_followed(columns, followed):
    known, rows = world(joins=())
    invoice = known.table(INVOICE)
    held = [*invoice.columns, *(ident(name) for name in columns.values())]
    known = retabled(known, INVOICE, columns=held)
    new = [joined(i, INVOICE, CUSTOMER, (name, "id")) for i, name in columns.items()]
    known = known.model_copy(update={"joins": [*new, *known.joins]})
    rows[INVOICE] = [(*row, row[1], row[1]) for row in rows[INVOICE]]
    known = measured(known, rows)
    assert [j.id for j in join_path(known, INVOICE, CUSTOMER)] == [followed]


def test_the_parent_s_own_key_goes_before_a_name():
    known, rows = world(joins=(PAYER,))
    named = {"customer_code": known.table(INVOICE).columns[3]}
    [(name, was)] = named.items()
    columns = [
        c if c is not was else c.model_copy(update={"name": name})
        for c in known.table(INVOICE).columns
    ]
    known = retabled(known, INVOICE, columns=columns)
    code = joined("a_code", INVOICE, CUSTOMER, (name, "code"))
    known = known.model_copy(update={"joins": [code, *known.joins]})
    known = measured(known, rows)
    assert len(relationships(known, INVOICE, CUSTOMER)) == 1
    assert [j.id for j in join_path(known, INVOICE, CUSTOMER)] == [PAYER]


def test_what_a_document_says_goes_before_the_parent_s_own_key_and_a_name():
    """ "The customer of an invoice is the one of its code": followed for every reference that
    names none, though the buyer is by the customer's own key."""
    known, rows = world(joins=(BUYER, CODE))
    bound = [ConceptBinding(table=CUSTOMER, columns=["id"], identity=True)]
    concept = Concept(name="customer", label="customer", bindings=bound)
    known = measured(known.model_copy(update={"concepts": [concept]}), rows)
    assert [j.id for j in join_path(known, INVOICE, CUSTOMER)] == [BUYER]
    read = {"rows": INVOICE, "table": CUSTOMER, "column": "id", "concept": "customer"}
    structure = {"reads": [read | {"via": [CODE]}]}
    rule = SimpleNamespace(
        usable=True, structure=structure, document_name="rules", document_id="rules"
    )
    known._document_definitions = [rule]
    assert [j.id for j in join_path(known, INVOICE, CUSTOMER)] == [CODE]
    assert [j.id for j in join_path(known, INVOICE, REGION)] == [CODE, "region"]
    # After the rows part it is counted so, by the customer's name too.
    rows[INVOICE][7] = ("i7", "c7", "c7", "k8", 7)
    counted = dict(answered(known, rows, by()))
    assert (counted["name 7"], counted["name 8"]) == (37, 53)


# ---- held to one relationship alone, on many drawn questions ------------------------------


def busy():
    """Invoices with the day each was issued, customers called by their name, with the day each
    joined and what each is trusted with, some of no invoice and some of no visit."""
    known, rows = visited(*world())
    dated = [*known.table(INVOICE).columns, column("issued_on", "date", "time")]
    known = retabled(known, INVOICE, columns=dated)
    rows[INVOICE] = [
        (*row, READ_ON + timedelta(days=i * 7 % 40)) for i, row in enumerate(rows[INVOICE])
    ]
    more = [column("joined_on", "date", "time"), column("credit", "bigint", "measure")]
    known = retabled(known, CUSTOMER, columns=[*known.table(CUSTOMER).columns, *more])
    rows[CUSTOMER] += [(f"c{i}", f"k{i}", f"name {i}", f"r{i % 3}") for i in range(30, 36)]
    rows[CUSTOMER] = [
        (*row, READ_ON + timedelta(days=i * 3 % 40), i % 7) for i, row in enumerate(rows[CUSTOMER])
    ]
    known = retabled(known, CUSTOMER, names={"id": "name"})
    figures = [
        MetricKnowledge(
            id=name, name=name, label=name, table=of, aggregation=how, target_column=what,
            time_column=None,
        )
        for name, of, how, what in (
            ("amount", INVOICE, "sum", "amount"), ("visits", VISIT, "count", None),
        )
    ]  # fmt: skip
    return known.model_copy(update={"metrics": figures}), rows


SHAPES = (
    "one", "own_condition", "computed", "two_tables", "ratio", "over", "every", "every_over",
    "window", "beside",
)  # fmt: skip


def question(draw: random.Random, shape: str) -> tuple[QuerySpec, bool]:
    """A question of the invoices by their customer, each reference by the buyer, by the payer
    or by neither named, and whether one names neither."""
    listed_, across = shape.startswith("every"), shape in ("two_tables", "ratio")
    # The invoices' own column of one role, the customer's name beside it, and what is by none.
    of_one = listed_ or shape == "beside"
    role = draw.choice((BUYER, PAYER))
    unnamed = []

    def via(target, own=not across):
        # Figures of two tables are read by one reference, which can name neither's own path.
        # Every customer is asked of one role: of two, they are two (the tests above).
        roles = (None, None, role) if of_one else (None, None, BUYER, PAYER)
        named = draw.choice(roles) if own else None
        unnamed.append(named is None)
        return [named, *(["region"] if target == REGION else [])] if named else []

    def broken_down():
        own = [(INVOICE, "buyer"), (INVOICE, "payer")]
        if of_one:
            own = [(INVOICE, role)]
        options = [(CUSTOMER, "id"), (CUSTOMER, "name"), (CUSTOMER, "region"), (REGION, "name")]
        target, name = draw.choice([*options, *([(VISIT, "customer")] if across else own)])
        if target == VISIT:
            unnamed.append(True)
        reached = via(target) if target in (CUSTOMER, REGION) else []
        return Dimension(table=target, column=name, label=name, via=reached)

    def kept(own=not across):
        target, name, op, value = draw.choice(
            [
                (CUSTOMER, "region", "=", "r1"),
                (CUSTOMER, "region", "!=", "r1"),
                (CUSTOMER, "name", "in", ["name 1", "name 2", "name 31"]),
                (REGION, "name", "in", ["region 1", "region 2"]),
            ]
        )
        return Condition(table=target, column=name, op=op, value=value, via=via(target, own))

    fields = {"measures": [AMOUNT], "limit": 1000}
    fields["dimensions"] = [broken_down()]
    if shape == "beside":
        fields["dimensions"].insert(0, Dimension(table=INVOICE, column=role, label="own"))
    fields["filters"] = [kept() for _ in range(draw.randint(0, 2))]
    if shape == "own_condition" or (shape == "two_tables" and draw.random() < 0.4):
        # The figure's own condition, which names a path of the invoices alone.
        fields["measures"] = [AMOUNT.model_copy(update={"filters": [kept(own=True)]})]
    if shape == "computed":
        credit = ColumnRef(table=CUSTOMER, column="credit", via=via(CUSTOMER))
        amount = Expression(column=ColumnRef(table=INVOICE, column="amount"))
        weighed = Expression(op="*", left=amount, right=Expression(column=credit))
        fields["measures"] = [
            Measure(table=INVOICE, aggregation="sum", expression=weighed, label="weighed")
        ]
    if shape == "two_tables":
        fields["measures"] = draw.sample([*fields["measures"], VISITS], 2)
    if shape == "ratio":
        fields["measures"] = [Measure(metric="amount", divide_by="visits", label="a visit's")]
    if shape == "window":
        issued = ColumnRef(table=INVOICE, column="issued_on")
        joined_on = ColumnRef(table=CUSTOMER, column="joined_on", via=via(CUSTOMER))
        fields["windows"] = [
            Window(column=issued, anchor=joined_on, start_days=0, end_days=draw.randint(1, 30))
        ]
    if shape in ("over", "every_over"):
        inner = [*fields["dimensions"], Dimension(table=INVOICE, column="id", label="invoice")]
        fields = {
            "over": InnerQuery(measures=[AMOUNT], dimensions=inner, filters=fields["filters"]),
            "measures": [Measure(table="over", aggregation="avg", column="m0", label="average")],
            "dimensions": [Dimension(table="over", column="d0", label="who")],
            "limit": 1000,
        }
    if listed_:
        fields["dimensions"][0].fill = True
    return QuerySpec(answerable=True, **fields), any(unnamed)


def by_one(spec):
    """The question with every role the buyer's, by its columns and its relationships."""
    return QuerySpec.model_validate_json(spec.model_dump_json().replace('"payer"', '"buyer"'))


@pytest.fixture(scope="module")
def ready():
    known, rows = busy()
    return measured(known, rows), filled(known, rows)


@pytest.mark.parametrize("block", range(8))
def test_a_question_counts_as_by_one_relationship_alone_and_says_once_that_it_followed_one(
    ready, block
):
    known, db = ready
    alone = known.model_copy(
        update={"joins": [j for j in known.joins if j.id != PAYER], "same_rows": []}
    )
    draw, seen = random.Random(block), Counter()
    for at in range(80):
        shape = SHAPES[at % len(SHAPES)]
        spec, unnamed = question(draw, shape)
        try:
            planned = compile_plan(known, spec)
        except PlanRefusal as refusal:
            assert refused(alone, by_one(spec)) == refusal.code, (at, spec)
            seen[shape, "refused"] += 1
            continue
        same = compile_plan(alone, by_one(spec))
        rows = sorted(_ran(db, planned.sql), key=str)
        assert rows == sorted(_ran(db, same.sql), key=str), (at, shape, spec)
        # What is said is said once, and that one was followed exactly where none was named.
        words = [n.model_dump_json() for n in planned.notes]
        assert len(set(words)) == len(words), (at, shape, spec)
        assert len(said(planned)) == unnamed, (at, shape, spec)
        assert not said(same)
        seen[shape, unnamed] += 1
    assert {shape for shape, how in seen if how is True} == set(SHAPES), seen
    assert sum(n for (_, how), n in seen.items() if how == "refused") < 10, seen


def test_the_day_of_each_of_two_named_is_no_day_of_itself():
    """The day the buyer joined, by the day the payer did: each is named, and the two that the
    analysis read as one are two that the question tells apart. Named once, it is the one."""
    known, rows = busy()
    known = measured(known, rows)
    day = ColumnRef(table=CUSTOMER, column="joined_on")
    by_buyer, by_payer = (day.model_copy(update={"via": [role]}) for role in (BUYER, PAYER))

    def within(anchor):
        window = Window(column=by_buyer, anchor=anchor, start_days=0, end_days=1)
        return by().model_copy(update={"dimensions": [], "windows": [window]})

    assert answered(known, rows, within(by_payer)) == [(sum(range(60)),)]
    assert refused(known, within(day)) == "window.anchor_self"


def test_a_fact_kept_from_before_is_of_the_day_it_was_read():
    known, rows = world()
    known = held_by_files(known)
    before = measured(known, rows, read_on=READ_ON)
    again = measured(known, rows, previous=before, read_on=date(2026, 9, 30))
    assert [f.read_on for f in again.same_rows] == [READ_ON]
    # Read again, it is of the day it is.
    anew = measured(known, rows, previous=before, read_on=date(2026, 9, 30), again=True)
    assert [f.read_on for f in anew.same_rows] == [date(2026, 9, 30)]


def test_a_relationship_changed_since_is_followed_for_nothing():
    known, _ = told_on()
    parted = changed(known, PAYER, pairs=[("payer", "code")])
    assert refused(parted, by()) == "path.ambiguous"
    [step] = join_path(known, INVOICE, CUSTOMER, via=[PAYER])
    assert step.evidence.one_of is None


def test_a_fact_of_other_tables_tells_nothing_of_these():
    known, _ = world()
    other = SameRows(
        table=PARCEL,
        other_table=CUSTOMER,
        paths=[[BUYER], [PAYER]],
        read=["x", "y"],
        rows=60,
        met=60,
    )
    known = known.model_copy(update={"same_rows": [other]})
    assert refused(known, by()) == "path.ambiguous"
