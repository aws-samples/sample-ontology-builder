"""Constructs only the plan answers (query/plan_only.py): registered once,
each found by its detector (a later path never answers one: answer._held). A relationship
named is one where another could be meant, by whose word it is."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.query.plan_only import (
    PlanOnly,
    all_kept,
    chooses_a_role,
    plan_only,
    register,
    relationship,
)
from core.query.spec import ColumnRef, Condition, ConditionTree, Expression, Measure

sys.path.insert(0, str(Path(__file__).parent))
from test_same_rows import (
    BUYER,
    CUSTOMER,
    INVOICE,
    PAYER,
    _only_the_payer_differs,
    by,
    measured,
    world,
)


def test_a_construct_is_registered_once():
    with pytest.raises(ValueError, match="twice"):
        register(PlanOnly("code_set", (), lambda spec: False))


@pytest.fixture
def one():
    """The buyer and the payer of every invoice so far are one customer."""
    return measured(*world())


@pytest.fixture
def two():
    known, rows = world()
    _only_the_payer_differs(rows)
    return measured(known, rows)


def test_one_the_writer_named_among_those_that_are_one_is_no_choice(one, two):
    spec = by(via=[PAYER])
    assert not chooses_a_role(spec, one) and plan_only(spec, one) is None
    assert chooses_a_role(spec, two) and plan_only(spec, two) == "join.via"


def test_one_a_person_picked_is_their_choice_the_day_the_rows_part_and_before(one, two):
    spec = by(via=[PAYER])
    for known in (one, two):
        assert chooses_a_role(spec, known, picked=True)
        assert plan_only(spec, known, picked=True) == "join.via"
    # The only relationship between two tables was never one of several to pick.
    alone, _ = world(joins=(PAYER,))
    assert not chooses_a_role(spec, alone, picked=True)
    assert plan_only(spec, alone, picked=True) is None
    # Nor is one they did not name.
    assert not chooses_a_role(by(), one, picked=True)


def of_region(**more):
    return Condition(table=CUSTOMER, column="region", op="=", value="r1", via=[PAYER], **more)


def weighed(**more):
    """The amount times what the payer's row holds, computed on each invoice."""
    paid = Expression(column=ColumnRef(table=CUSTOMER, column="region", via=[PAYER]))
    amount = Expression(column=ColumnRef(table=INVOICE, column="amount"))
    figure = Expression(op="*", left=amount, right=paid, **more)
    return Measure(table=INVOICE, aggregation="sum", expression=figure, label="weighed")


@pytest.mark.parametrize(
    ("written", "defined"),
    [
        ({"filters": [ConditionTree(all_of=[of_region()])]},
         {"filters": [ConditionTree(all_of=[of_region()], held="rich@1")]}),
        ({"measures": [weighed()]}, {"measures": [weighed(held="weight@1")]}),
        ({"measures": [weighed()]}, {"measures": [weighed().model_copy(update={"held": "w@1"})]}),
    ],
)  # fmt: skip
def test_one_a_definition_names_is_its_owner_s_choice(one, written, defined):
    """The code wrote the definition in where the conversation held it: its relationship is
    the one the person who defined it, or the document, says."""
    asked = by().model_copy(update=written)
    assert not chooses_a_role(asked, one)
    asked = by().model_copy(update=defined)
    assert chooses_a_role(asked, one) and plan_only(asked, one) == "join.via"
    # Read again by another, it is not the reading that was kept.
    other = type(asked).model_validate_json(asked.model_dump_json().replace(PAYER, BUYER))
    kept = relationship(asked, one)
    assert not all_kept(relationship(other, one), kept)
    # Written out by the same one, though no definition says it there, it is.
    assert all_kept(relationship(by().model_copy(update=written), one), kept)


def test_one_a_document_s_rule_reads_the_column_by_is_the_document_s_choice(one):
    rule = {
        "rows": INVOICE, "table": CUSTOMER, "column": "region", "name": "an invoice's region",
        "via": [PAYER], "concept": "region",
    }  # fmt: skip
    one._document_definitions = [
        SimpleNamespace(
            usable=True, structure={"mapped": True, "reads": [rule]}, document_name="Billing",
            document_id="doc",
        )
    ]  # fmt: skip
    assert chooses_a_role(by(column_="region", via=[PAYER]), one)
    # Another column of the customer, or another relationship, is the writer's own.
    assert not chooses_a_role(by(via=[PAYER]), one)
    assert not chooses_a_role(by(column_="region", via=[BUYER]), one)


def test_what_the_writer_named_is_the_same_reading_by_either_while_they_are_one(one, two):
    for known, same in ((one, True), (two, False)):
        buyer, payer = (relationship(by(via=[role]), known) for role in (BUYER, PAYER))
        assert all_kept(buyer, payer) is same and all_kept(payer, buyer) is same
