"""Rows elsewhere of a subject that several relationships tie a table's rows to, the analysis
having read every one of them to reach one row of it (query/plan/same_rows.py): tied by one of
them, as were it the only one there is, and said to be. Where they are not one, or a row names
no subject there is, or the question names two of them, whose rows are asked about is not
known, and is refused as before. Synthetic tables only."""

import random
import re
from collections import Counter
from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_query_semantics import _ran, column
from test_same_rows import (
    BUYER,
    CODE,
    CUSTOMER,
    INVOICE,
    PAYER,
    filled,
    ident,
    joined,
    measured,
    retabled,
    table,
    world,
)
from test_same_rows_alike import (
    AMOUNT,
    READ_ON,
    SHAPES,
    VISIT,
    VISITS,
    answered,
    busy,
    by_one,
    every,
    question,
    said,
    visited,
)

from core.knowledge.model import Concept, ConceptBinding, SharedAxis
from core.query.firewall import DataScope, visible
from core.query.plan import PlanRefusal, compile_plan
from core.query.route_rules import routed
from core.query.spec import (
    ColumnRef,
    Condition,
    Dimension,
    During,
    InnerQuery,
    Measure,
    QuerySpec,
    RowsHaving,
    RowsIn,
    Window,
)

VISITOR, GUEST, AGENT = "visited_by", "guest", "agent"
STAY = "d.stay"
CUSTOMERS = Measure(table=CUSTOMER, aggregation="count", label="customers")


def own_key(known):
    """The customers' key found one row's each, as the analysis finds it."""
    return retabled(known, CUSTOMER, key_columns=["id"], key_verified=True)


def shop(joins=(BUYER, PAYER)):
    """Two invoices of each of 30 customers, and visits of the first 24: three of each of the
    first twelve, two of each of the others."""
    known, rows = visited(*world(joins=joins))
    rows[VISIT] = [(f"v{i}", f"c{i % 24}", i) for i in range(60)]
    return own_key(known), rows


def hosted(known, rows):
    """The visits name their customer twice, as the invoices do."""
    known = retabled(known, VISIT, columns=[*known.table(VISIT).columns, ident("guest")])
    known = known.model_copy(
        update={"joins": [*known.joins, joined(GUEST, VISIT, CUSTOMER, ("guest", "id"))]}
    )
    rows[VISIT] = [(*row, row[1]) for row in rows[VISIT]]
    return known, rows


def ask(*rows_in, measures=(AMOUNT,), **more):
    return QuerySpec(
        answerable=True, measures=list(measures), rows_in=list(rows_in), limit=1000, **more
    )


def named(join, column_="name"):
    return Dimension(table=CUSTOMER, column=column_, label="who", via=[join])


def refused(known, spec):
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, spec)
    return error.value.code


def relationships_said(planned):
    return [n.params["relationship"] for n in said(planned)]


def tied_by(planned):
    """The column of the invoices a visit's customer is compared with."""
    [column_] = re.findall(r't\d"?\."customer" = t0\."(\w+)"', planned.sql)
    return column_


BY_BUYER, BY_PAYER = "invoice → customer(buyer)", "invoice → customer(payer)"
BY_VISITOR = "visit → customer(customer)"
THRICE = RowsHaving(aggregation="count", op=">=", value=3)
# The amounts of the invoices of the customers with visits, and with three: i and 30 + i of each.
WITH_VISITS, WITH_THREE = sum(2 * i + 30 for i in range(24)), sum(2 * i + 30 for i in range(12))
ALL = sum(range(60))


# ---- the counted rows' subject, by one of several -----------------------------------------


@pytest.mark.parametrize(
    ("elsewhere", "amount"),
    [
        (RowsIn(table=VISIT), WITH_VISITS),
        (RowsIn(table=VISIT, present=False), ALL - WITH_VISITS),
        (RowsIn(table=VISIT, having=THRICE), WITH_THREE),
        (RowsIn(table=VISIT, having=THRICE, present=False), ALL - WITH_THREE),
        (
            RowsIn(
                table=VISIT,
                filters=[Condition(table=VISIT, column="minutes", op=">=", value="48")],
                subject=CUSTOMER,
            ),
            WITH_THREE,
        ),
    ],
)
def test_the_rows_of_a_subject_named_twice_are_tied_by_one_relationship_and_said_to_be(
    elsewhere, amount
):
    known, rows = shop()
    assert refused(known, ask(elsewhere)) == "rows_in.tie"
    known = measured(known, rows)
    planned = compile_plan(known, ask(elsewhere))
    assert _ran(filled(known, rows), planned.sql) == [(amount,)]
    assert relationships_said(planned) == [BY_BUYER]
    # As it is counted where there is that relationship alone, of which there is nothing to say.
    alone = known.model_copy(update={"joins": [j for j in known.joins if j.id != PAYER]})
    only = compile_plan(alone, ask(elsewhere))
    assert (only.sql, said(only)) == (planned.sql, [])


def test_the_subjects_counted_are_those_of_the_other_rows_by_one_of_them():
    """The customers whose invoices come to 60 and more: the invoices name them twice."""
    known, rows = shop()
    dear = RowsHaving(aggregation="sum", column="amount", op=">=", value=60)
    spec = ask(RowsIn(table=INVOICE, having=dear), measures=[CUSTOMERS])
    assert refused(known, spec) == "rows_in.tie"
    planned = compile_plan(measured(known, rows), spec)
    assert _ran(filled(known, rows), planned.sql) == [(15,)]  # 2i + 30 from i = 15 on
    assert relationships_said(planned) == [BY_BUYER]


def test_a_measure_and_a_breakdown_are_tied_so_too():
    known, rows = shop()
    known = measured(known, rows)
    visitors = AMOUNT.model_copy(update={"rows_in": [RowsIn(table=VISIT)], "label": "visitors'"})
    planned = compile_plan(known, ask(measures=[AMOUNT, visitors]))
    assert _ran(filled(known, rows), planned.sql) == [(ALL, WITH_VISITS)]
    assert relationships_said(planned) == [BY_BUYER]
    apart = Dimension(table=INVOICE, column="", label="visits?", rows_in=RowsIn(table=VISIT))
    planned = compile_plan(known, ask(dimensions=[apart]))
    got = _ran(filled(known, rows), planned.sql)
    assert sorted(r[1] for r in got) == sorted([WITH_VISITS, ALL - WITH_VISITS])
    assert relationships_said(planned) == [BY_BUYER]


def test_a_question_over_an_inner_one_is_tied_in_it():
    known, rows = shop()
    known = measured(known, rows)
    spec = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=[AMOUNT],
            dimensions=[Dimension(table=INVOICE, column="buyer", label="buyer")],
            rows_in=[RowsIn(table=VISIT)],
        ),
        measures=[Measure(table="over", aggregation="count", label="customers")],
    )
    planned = compile_plan(known, spec)
    assert _ran(filled(known, rows), planned.sql) == [(24,)]
    assert relationships_said(planned) == [BY_BUYER]


def test_both_tables_may_name_the_subject_twice():
    known, rows = hosted(*shop())
    only_ours = known.model_copy(update={"joins": [j for j in known.joins if j.id != GUEST]})
    # The other table's rows not read to be of one customer, whose they are is not known.
    assert refused(measured(only_ours, rows).model_copy(update={"joins": known.joins}), (
        ask(RowsIn(table=VISIT))
    )) == "rows_in.tie"  # fmt: skip
    known = measured(known, rows)
    planned = compile_plan(known, ask(RowsIn(table=VISIT)))
    assert _ran(filled(known, rows), planned.sql) == [(WITH_VISITS,)]
    assert relationships_said(planned) == [BY_BUYER, BY_VISITOR]


def test_figures_of_two_tables_are_each_tied_by_its_own():
    known, rows = hosted(*shop())
    known = measured(known, rows)
    amounts = AMOUNT.model_copy(update={"rows_in": [RowsIn(table=VISIT, having=THRICE)]})
    visits = VISITS.model_copy(
        update={
            "rows_in": [
                RowsIn(
                    table=INVOICE,
                    filters=[Condition(table=INVOICE, column="amount", op=">=", value="40")],
                )
            ]
        }
    )
    planned = compile_plan(known, ask(measures=[amounts, visits]))
    # Of the visits, those of the customers of an invoice of 40 or more: three of each of c10
    # and c11, two of each of the next twelve.
    assert _ran(filled(known, rows), planned.sql) == [(WITH_THREE, 30)]
    assert set(relationships_said(planned)) == {BY_BUYER, BY_VISITOR}
    assert len(said(planned)) == 2


# ---- rows that came after the analysis ----------------------------------------------------


@pytest.mark.parametrize("role", [None, BUYER, PAYER])
def test_a_row_whose_followed_relationship_is_empty_is_of_no_one_with_rows_or_without(role):
    """The rule of one relationship holds of the one followed: which it is, is the one the
    question names, else the one that stands for them all."""
    known, rows = shop()
    known = measured(known, rows)
    at = ("buyer", "payer")
    # One names its buyer alone, the other its payer alone: customers with visits, both.
    rows[INVOICE] += [("i60", "c1", None, "k1", 1000), ("i61", None, "c2", "k2", 20000)]
    counted = 20000 if role == PAYER else 1000
    more = {"dimensions": [named(role)]} if role else {}
    for present, before in ((True, WITH_VISITS), (False, ALL - WITH_VISITS)):
        planned = compile_plan(known, ask(RowsIn(table=VISIT, present=present), **more))
        got = sum(r[-1] for r in _ran(filled(known, rows), planned.sql))
        assert got == before + (counted if present else 0), (role, present)
        assert relationships_said(planned) == [BY_PAYER if role == PAYER else BY_BUYER]
        assert (f'NOT t0."{at[role == PAYER]}" IS NULL' in planned.sql) is not present


def test_a_row_of_an_unknown_customer_leaves_them_as_many_readings_as_before():
    """Both reach no row from it: that is one relationship where a customer's column is read,
    and two where the key the row holds says whose it is."""
    known, rows = shop()
    rows[INVOICE] += [("i60", "gone", None, "", 1000)]
    known = measured(known, rows)
    [fact] = known.same_rows
    assert (fact.rows, fact.met) == (61, 60)
    names = Dimension(table=CUSTOMER, column="name", label="who")
    assert compile_plan(known, ask(dimensions=[names]))
    for present in (True, False):
        assert refused(known, ask(RowsIn(table=VISIT, present=present))) == "rows_in.tie"


# ---- asked by one who sees a part of the data ---------------------------------------------


def seen_in_part(known, *denied):
    """The knowledge of one who may read these tables, and not every one there is, as the
    firewall gives it."""
    tables = frozenset({CUSTOMER, INVOICE, VISIT})
    return visible(known, DataScope(tables=tables, denied_columns=frozenset(denied)))


def with_lost(lost):
    """The shop, and as many invoices of customers since taken out: the buyer's id was kept,
    the payer's emptied."""
    known, rows = shop()
    rows[INVOICE] += [(f"i{60 + i}", f"gone{i}", None, "", 1000) for i in range(lost)]
    return measured(known, rows), rows


OF_THOSE = AMOUNT.model_copy(update={"rows_in": [RowsIn(table=VISIT)], "label": "of those"})
SPLIT = Dimension(table=INVOICE, column="", label="visits?", rows_in=RowsIn(table=VISIT))
ELSEWHERE = {
    "those with": ask(RowsIn(table=VISIT)),
    "those without": ask(RowsIn(table=VISIT, present=False)),
    "those with three": ask(RowsIn(table=VISIT, having=THRICE)),
    "by the payer": ask(RowsIn(table=VISIT), dimensions=[named(PAYER)]),
    "one figure's": ask(measures=[AMOUNT, OF_THOSE]),
    "a breakdown": ask(dimensions=[SPLIT]),
    "the customers": ask(RowsIn(table=INVOICE), measures=[CUSTOMERS]),
}


@pytest.mark.parametrize("asked", ELSEWHERE)
def test_one_who_sees_a_part_is_refused_whether_or_not_every_row_reached_a_customer(asked):
    """How many rows were compared, and how many of them reached a customer, is of rows that may
    not be theirs. An answer where each did and a refusal where not would tell them."""
    spec, told = ELSEWHERE[asked], []
    for lost in (0, 6):
        known, _ = with_lost(lost)
        [fact] = known.same_rows
        assert (fact.rows, fact.met, fact.all_met) == (60 + lost, 60, lost == 0)
        if lost:
            assert refused(known, spec) == "rows_in.tie"
        else:
            assert compile_plan(known, spec)
        member = seen_in_part(known)
        [theirs] = member.same_rows
        assert (theirs.rows, theirs.met, theirs.all_met) == (0, 0, False)
        with pytest.raises(PlanRefusal) as error:
            compile_plan(member, spec)
        assert error.value.code == "rows_in.tie"
        told.append(error.value.params)
    assert told[0] == told[1]


def test_one_who_sees_one_of_the_two_relationships_is_answered_by_it():
    """Of the other, and of what it was compared in, nothing is theirs to see."""
    known, rows = with_lost(6)
    member = seen_in_part(known, f"{INVOICE}.payer")
    assert member.same_rows == []
    planned = compile_plan(member, ask(RowsIn(table=VISIT)))
    assert _ran(filled(known, rows), planned.sql) == [(WITH_VISITS,)]
    assert tied_by(planned) == "buyer" and not said(planned)


@pytest.mark.parametrize("lost", [0, 6])
def test_what_an_answer_says_of_the_rows_compared_is_of_those_that_reached_one(lost):
    """A customer's column is read by either relationship, whatever a row that reaches none holds
    of it. Who is not told how many rows reached one is not told that each of them did."""
    known, _ = with_lost(lost)
    names = ask(dimensions=[Dimension(table=CUSTOMER, column="name", label="who")])
    for whose, seen in (
        (known, "연결된 invoice 60행이 각각 어느 관계로"),
        (seen_in_part(known), "연결된 행이 각각 어느 관계로"),
    ):
        [note] = said(compile_plan(whose, names))
        assert seen in note.text


# ---- where they are not one ---------------------------------------------------------------


def test_relationships_that_part_at_one_row_are_refused_as_before():
    known, rows = shop()
    rows[INVOICE][7] = ("i7", "c7", "c8", "k7", 7)
    known = measured(known, rows)
    assert not known.same_rows
    assert refused(known, ask(RowsIn(table=VISIT))) == "rows_in.tie"


def test_of_three_two_that_are_one_do_not_say_whose_rows_they_are():
    known, rows = shop()
    known = retabled(known, INVOICE, columns=[*known.table(INVOICE).columns, ident("agent")])
    joins = [*known.joins, joined(AGENT, INVOICE, CUSTOMER, ("agent", "id"))]
    known = known.model_copy(update={"joins": joins})
    rows[INVOICE] = [(*row, f"c{(i + 1) % 30}") for i, row in enumerate(rows[INVOICE])]
    known = measured(known, rows)
    [fact] = known.same_rows
    assert fact.paths == [[BUYER], [PAYER]]
    assert refused(known, ask(RowsIn(table=VISIT))) == "rows_in.tie"
    # Nor where the question reads something else by one of them.
    for role in (BUYER, PAYER, AGENT):
        assert refused(known, ask(RowsIn(table=VISIT), dimensions=[named(role)])) == "rows_in.tie"


def test_of_three_told_to_be_one_by_two_reads_each_row_of_both_has_reached_a_customer():
    """The agent was compared with the payer on another day. Where a row reached no customer in
    one of the two readings, that each did in the other says nothing of it."""
    known, rows = shop()
    known = retabled(known, INVOICE, columns=[*known.table(INVOICE).columns, ident("agent")])
    joins = [*known.joins, joined(AGENT, INVOICE, CUSTOMER, ("agent", "id"))]
    known = known.model_copy(update={"joins": joins})
    rows[INVOICE] = [(*row, row[1]) for row in rows[INVOICE]]
    [fact] = measured(known, rows).same_rows
    of = dict(zip((path[0] for path in fact.paths), fact.read, strict=True))

    def told_of(met, *ids):
        update = {"paths": [[i] for i in ids], "read": [of[i] for i in ids], "met": met}
        return fact.model_copy(update=update)

    spec = ask(RowsIn(table=VISIT))
    for one, other in ((60, 60), (60, 59), (59, 60)):
        facts = [told_of(one, BUYER, PAYER), told_of(other, PAYER, AGENT)]
        told = known.model_copy(update={"same_rows": facts})
        if one == other:
            planned = compile_plan(told, spec)
            assert _ran(filled(told, rows), planned.sql) == [(WITH_VISITS,)]
        else:
            assert refused(told, spec) == "rows_in.tie"


def test_another_column_of_the_subject_does_not_tie_it():
    """One relationship is to the customer's own key and one to the code it is also told by:
    the rows elsewhere are of who it is (D8), whichever is read elsewhere."""
    known, rows = shop(joins=(BUYER, CODE))
    known = measured(known, rows)
    for more in ({}, {"dimensions": [named(CODE)]}):
        planned = compile_plan(known, ask(RowsIn(table=VISIT), **more))
        assert tied_by(planned) == "buyer"
        assert not said(planned)  # there is one to its own key: nothing was chosen


def test_two_tables_that_name_it_by_different_columns_are_not_tied():
    known, rows = shop()
    visit = [c if c.name != "customer" else ident("customer") for c in known.table(VISIT).columns]
    known = retabled(known, VISIT, columns=visit)
    by_code = joined(VISITOR, VISIT, CUSTOMER, ("customer", "code"))
    joins = [by_code if j.id == VISITOR else j for j in known.joins]
    known = known.model_copy(update={"joins": joins})
    rows[VISIT] = [(i, who.replace("c", "k"), n) for i, who, n in rows[VISIT]]
    known = measured(known, rows)
    assert known.same_rows
    assert refused(known, ask(RowsIn(table=VISIT))) == "rows_in.tie"
    customers = ask(RowsIn(table=INVOICE), measures=[CUSTOMERS])
    assert compile_plan(known, customers)


def test_a_code_measured_to_be_the_id_ties_by_the_relationship_followed():
    """The visits name their customer by a code that is the id: found so of the buyers' values,
    or of the payers', it ties the rows followed by that one alone."""
    known, rows = shop()
    by_code = joined(VISITOR, VISIT, CUSTOMER, ("customer", "code"))
    joins = [by_code if j.id == VISITOR else j for j in known.joins]
    known = known.model_copy(update={"joins": joins})
    rows[CUSTOMER] = [(who, who, *rest) for who, _, *rest in rows[CUSTOMER]]
    known = measured(known, rows)
    by_payer = {"dimensions": [named(PAYER, "region")]}
    for column_, more, others in (("buyer", {}, by_payer), ("payer", by_payer, {})):
        pair = {"table": INVOICE, "column": column_, "other_table": VISIT}
        alike = SharedAxis(id="s", shared=24, overlap=1.0, other_column="customer", **pair)
        told = known.model_copy(update={"shared_domains": [alike]})
        planned = compile_plan(told, ask(RowsIn(table=VISIT), **more))
        got = _ran(filled(told, rows), planned.sql)
        assert (sum(r[-1] for r in got), tied_by(planned)) == (WITH_VISITS, column_)
        assert refused(told, ask(RowsIn(table=VISIT), **others)) == "rows_in.tie"
        assert refused(known, ask(RowsIn(table=VISIT), **more)) == "rows_in.tie"


# ---- what the question, a person or a document names --------------------------------------


@pytest.mark.parametrize(
    ("role", "followed", "column_"), [(BUYER, BY_BUYER, "buyer"), (PAYER, BY_PAYER, "payer")]
)
def test_the_one_the_question_names_is_the_one_they_are_tied_by(role, followed, column_):
    known, rows = shop()
    known = measured(known, rows)
    condition = Condition(table=CUSTOMER, column="region", op="!=", value="r1", via=[role])
    amounts = AMOUNT.model_copy(update={"filters": [condition]})
    for spec in (
        ask(RowsIn(table=VISIT), dimensions=[named(role)]),
        ask(RowsIn(table=VISIT), filters=[condition]),
        ask(RowsIn(table=VISIT), measures=[amounts]),
    ):
        planned = compile_plan(known, spec)
        assert tied_by(planned) == column_
        assert relationships_said(planned) == [followed]


def test_two_roles_named_do_not_say_which_of_them_is_asked_of():
    known, rows = shop()
    known = measured(known, rows)
    condition = Condition(table=CUSTOMER, column="region", op="=", value="r1", via=[PAYER])
    spec = ask(RowsIn(table=VISIT), dimensions=[named(BUYER)], filters=[condition])
    assert refused(known, spec) == "rows_in.tie"
    # Without the rows elsewhere it is answered, each as named.
    assert compile_plan(known, spec.model_copy(update={"rows_in": []}))


def document(known, conditions=()):
    """A document that says the customer of an invoice (of those that meet `conditions`) is the
    one who pays it."""
    bound = [ConceptBinding(table=CUSTOMER, columns=["id"], identity=True)]
    concept = Concept(name="customer", label="customer", bindings=bound)
    known = known.model_copy(update={"concepts": [concept]})
    read = {"rows": INVOICE, "table": CUSTOMER, "column": "id", "concept": "customer"}
    known._document_definitions = [
        SimpleNamespace(
            usable=True,
            structure={"reads": [read | {"via": [PAYER]}], "conditions": list(conditions)},
            document_name="rules",
            document_id="rules",
        )
    ]
    return known


def test_the_one_a_document_says_is_the_one_they_are_tied_by():
    known, rows = shop()
    known = document(measured(known, rows))
    who = Dimension(table=CUSTOMER, column="id", label="who")
    for spec in (ask(RowsIn(table=VISIT)), ask(RowsIn(table=VISIT), dimensions=[who])):
        spec, _ = routed(known, spec)
        planned = compile_plan(known, spec)
        assert tied_by(planned) == "payer"
        assert set(relationships_said(planned)) == {BY_PAYER}
    # A person's own word goes before it.
    spec, _ = routed(known, ask(RowsIn(table=VISIT), dimensions=[named(BUYER)]))
    assert tied_by(compile_plan(known, spec)) == "buyer"


def test_a_document_s_word_for_the_rows_asked_of_is_theirs_too():
    """Said of the dear invoices alone: a question of those reads the customer so, and asks the
    same one's visits. One of them all does not."""
    known, rows = shop()
    dear = {"table": INVOICE, "column": "amount", "op": ">=", "value": "40"}
    known = document(measured(known, rows), [dear])
    who = Dimension(table=CUSTOMER, column="id", label="who")
    asked = ask(RowsIn(table=VISIT), dimensions=[who])
    of_dear = asked.model_copy(update={"filters": [Condition.model_validate(dear)]})
    ruled, notes = routed(known, of_dear)
    assert [n.code for n in notes] == ["document.route"]
    assert tied_by(compile_plan(known, ruled)) == "payer"
    ruled, _ = routed(known, asked)
    assert tied_by(compile_plan(known, ruled)) == "buyer"


# ---- where one followed is not said yet ---------------------------------------------------


def test_every_customer_of_those_with_rows_elsewhere_is_refused_whichever_names_them():
    """The customers another table's rows keep are not said by their own (roster.every), by
    the column followed or by the other that names them."""
    known, rows = shop()
    known = measured(known, rows)
    breakdowns = [
        *(Dimension(table=INVOICE, column=role, label="who") for role in ("buyer", "payer")),
        *(named(role, "id") for role in (BUYER, PAYER)),
        Dimension(table=CUSTOMER, column="id", label="who"),
    ]
    for breakdown in breakdowns:
        assert compile_plan(known, every(breakdown))
        assert refused(known, every(breakdown, rows_in=[RowsIn(table=VISIT)])) == "plan.unplanned"


def test_every_other_thing_is_shown_beside_them():
    """Every issuer of an invoice, of the customers with visits alone: a condition of the
    invoices, which says nothing of which issuers there are."""
    known, rows = shop()
    issuer = table(
        "d.issuer",
        [ident("id"), column("name", "string", "attribute")],
        role="dimension",
        key_columns=["id"],
        key_verified=True,
        label="issuer",
    )
    known = retabled(known, INVOICE, columns=[*known.table(INVOICE).columns, ident("issuer")])
    known = known.model_copy(
        update={
            "tables": [*known.tables, issuer],
            "joins": [*known.joins, joined("issued_by", INVOICE, "d.issuer", ("issuer", "id"))],
        }
    )
    rows["d.issuer"] = [(f"s{i}", f"issuer {i}") for i in range(4)]
    rows[INVOICE] = [(*row, f"s{i % 30 // 12}") for i, row in enumerate(rows[INVOICE])]
    known = measured(known, rows)
    spec = every(
        Dimension(table="d.issuer", column="name", label="issuer"), rows_in=[RowsIn(table=VISIT)]
    )
    others = WITH_VISITS - WITH_THREE
    expected = [("issuer 0", WITH_THREE), ("issuer 1", others), ("issuer 2", 0), ("issuer 3", 0)]
    assert answered(known, rows, spec) == expected


def stays():
    """The days each customer stayed, named twice as the invoices name them."""
    known, rows = shop()
    dated = [*known.table(INVOICE).columns, column("issued_on", "date", "time")]
    known = retabled(known, INVOICE, columns=dated)
    rows[INVOICE] = [(*row, READ_ON) for row in rows[INVOICE]]
    days = [column(name, "date", "time") for name in ("came", "left")]
    stay = table(STAY, [ident("id"), ident("customer"), *days], key_columns=["id"], label="stay")
    known = known.model_copy(
        update={
            "tables": [*known.tables, stay],
            "joins": [*known.joins, joined("stayed", STAY, CUSTOMER, ("customer", "id"))],
        }
    )
    rows[STAY] = [(f"s{i}", f"c{i}", READ_ON, READ_ON + timedelta(days=i)) for i in range(30)]
    return known, rows


def test_the_periods_and_the_dates_of_a_subject_named_twice_are_asked_about_as_before():
    """Neither says yet which of several relationships it is read by."""
    known, rows = stays()
    known = measured(known, rows)
    issued = ColumnRef(table=INVOICE, column="issued_on")
    during = During(column=issued, table=STAY, start="came", end="left", per=CUSTOMER)
    since = Window(
        column=issued,
        anchor=ColumnRef(table=STAY, column="came"),
        per=CUSTOMER,
        start_days=0,
        end_days=7,
    )
    asked = {"rows_in.tie": ask(during=during), "point.tie": ask(windows=[since])}
    alone = known.model_copy(update={"joins": [j for j in known.joins if j.id != PAYER]})
    for code, spec in asked.items():
        assert refused(known, spec) == code
        assert compile_plan(alone, spec)


# ---- held to one relationship alone, on many drawn questions ------------------------------


def elsewhere(draw, spec):
    """The question with rows elsewhere asked of it: of the rows it counts, of one figure of
    theirs, or a breakdown of them into those with and those without."""
    having = RowsHaving(
        aggregation=draw.choice(["count", "sum"]), op=draw.choice([">=", "<"]), value=3
    )
    if having.aggregation == "sum":
        having = having.model_copy(update={"column": "minutes", "value": 120.0})
    late = Condition(table=VISIT, column="minutes", op=">=", value=draw.choice(["20", "60"]))
    asked = RowsIn(
        table=VISIT,
        present=draw.random() < 0.6,
        filters=[late] if draw.random() < 0.4 else [],
        having=having if draw.random() < 0.5 else None,
        subject=CUSTOMER if draw.random() < 0.3 else None,
    )
    if spec.over is not None:
        return spec.model_copy(update={"over": spec.over.model_copy(update={"rows_in": [asked]})})
    counts_invoices = [i for i, m in enumerate(spec.measures) if m.table == INVOICE]
    where = draw.choice(["rows", *(["measure"] if counts_invoices else []), "breakdown"])
    if where == "measure":
        measures = list(spec.measures)
        at = counts_invoices[0]
        measures[at] = measures[at].model_copy(update={"rows_in": [asked]})
        return spec.model_copy(update={"measures": measures})
    if where == "breakdown":
        kept = asked.model_copy(update={"present": True})
        split = Dimension(table=INVOICE, column="", label="visited?", rows_in=kept)
        return spec.model_copy(update={"dimensions": [*spec.dimensions, split]})
    return spec.model_copy(update={"rows_in": [asked]})


@pytest.fixture(scope="module")
def ready():
    """The visits, too, name their customer twice: some with none, some of no one's invoice."""
    known, rows = busy()
    known, rows = hosted(own_key(known), rows)
    return measured(known, rows), filled(known, rows)


@pytest.mark.parametrize("block", range(8))
def test_rows_elsewhere_are_counted_as_by_one_relationship_alone(ready, block):
    known, db = ready
    alone = known.model_copy(
        update={"joins": [j for j in known.joins if j.id not in (PAYER, GUEST)], "same_rows": []}
    )
    draw, seen = random.Random(1000 + block), Counter()
    for at in range(100):
        shape = SHAPES[at % len(SHAPES)]
        spec = elsewhere(draw, question(draw, shape)[0])
        text = spec.model_dump_json()
        roles = {r for r in (BUYER, PAYER) if f'"via":["{r}"' in text}
        same = by_one(spec)
        try:
            planned = compile_plan(known, spec)
        except PlanRefusal as refusal:
            # Two roles named are two whose visits may be asked for; else it is refused as it
            # is where there is one relationship.
            if refusal.code != "rows_in.tie" or len(roles) < 2:
                assert refused(alone, same) == refusal.code, (at, shape, spec)
            seen[shape, "refused", refusal.code] += 1
            continue
        assert len(roles) < 2, (at, shape, spec)
        only = compile_plan(alone, same)
        assert sorted(_ran(db, planned.sql), key=str) == sorted(_ran(db, only.sql), key=str), (
            at,
            shape,
            spec,
        )
        followed = relationships_said(planned)
        assert len(set(followed)) == len(followed), (at, shape, spec)
        assert {BY_PAYER if roles == {PAYER} else BY_BUYER, BY_VISITOR} <= set(followed)
        assert not said(only)
        seen[shape, "answered"] += 1
    answered_ = {shape for shape, how, *_ in seen if how == "answered"}
    assert {"one", "own_condition", "computed", "over", "window", "beside"} <= answered_, seen
