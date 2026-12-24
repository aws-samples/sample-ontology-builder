from datetime import UTC, datetime

import pytest
from test_query_semantics import _ran, column, join, loaded, snapshot, table

from core.query.join_contract import JoinVerification, signature
from core.query.plan import compile_plan
from core.query.plan.resolve_fields import _requested_parent_name
from core.query.plan.resolve_tables import bound_column
from core.query.requested_entity import entity_reply_words
from core.query.spec import Dimension, Measure, QuerySpec


def departments(*more):
    label = column("caption", "string", "attribute").model_copy(
        update={"description": "A descriptive name or label for the department."}
    )
    fields = [column("id", "string", "identifier"), label]
    fields += [label.model_copy(update={"name": name}) for name in more]
    return table("d.departments", fields, key_columns=["id"], key_verified=True)


def measured(child, parent, by, *, sampled=False, cover=1.0, unique=True):
    rel = join(child.id, parent.id, (by, "id"))
    proof = JoinVerification(
        project_id="p",
        source_id="s",
        signature=signature(rel.pairs, []),
        measured_at=datetime.now(UTC),
        child_sampled=sampled,
        parent_complete=True,
    )
    return rel.model_copy(
        update={"id": by, "verification": proof, "coverage": cover, "parent_unique": unique}
    )


def resolve(words, *, two_names=False, scoped=False, **measure):
    child = table("d.shipments", [column("department_ref", "string", "identifier")])
    parent = departments(*(["caption_two"] if two_names else []))
    s = snapshot([child, parent], [measured(child, parent, "department_ref", **measure)])
    s._scoped = scoped
    d = Dimension(table=child.id, column="department_ref", label="Department")
    with entity_reply_words(words, question="List shipments."):
        return _requested_parent_name(
            s, d, bound_column(child, "department_ref"), "List shipments."
        )


def test_requested_parent_name_is_bound_in_a_separate_domain():
    got = resolve(["Show the associated department and cost."])
    assert got is not None and got.name == "caption"


@pytest.mark.parametrize(
    "words",
    [
        ["Show the department ID only."],
        ["Show the associated department ID."],
        ["Show the associated department.", "Use department ID only instead."],
        ["Show the associated department.", "Scratch that."],
        ["Show the department that processed the associated payment."],
    ],
)
def test_unrequested_name_is_not_added(words):
    assert resolve(words) is None


@pytest.mark.parametrize(
    "settings",
    [{"sampled": True}, {"cover": 0.95}, {"unique": False}, {"scoped": True}, {"two_names": True}],
)
def test_requires_a_unique_measured_parent_and_unambiguous_name(settings):
    assert resolve(["Show the associated department."], **settings) is None


def test_the_name_requested_beside_each_of_two_roles_is_that_role_s():
    """The department that sent a shipment and the one that received it, each by its caption."""
    child = table(
        "d.shipments",
        [column("sent_by", "string", "identifier"), column("received_by", "string", "identifier")],
    )
    parent = departments()
    roles = ["sent_by", "received_by"]
    s = snapshot([child, parent], [measured(child, parent, role) for role in roles])
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=child.id, aggregation="count", label="shipments")],
        dimensions=[Dimension(table=child.id, column=role, label=role) for role in roles],
    )
    with entity_reply_words(["Show the associated department."], question="Shipments."):
        planned = compile_plan(s, spec, question="Shipments.")
    rows = {child.id: [("a", "b"), ("a", "b"), ("b", "a")], parent.id: [("a", "Air"), ("b", "Sea")]}
    got = sorted(_ran(loaded(s, rows), planned.sql))
    assert got == [("a", "Air", "b", "Sea", 2), ("b", "Sea", "a", "Air", 1)]
