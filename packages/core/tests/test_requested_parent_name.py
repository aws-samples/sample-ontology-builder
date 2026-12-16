from datetime import UTC, datetime

import pytest
from test_query_semantics import column, join, snapshot, table

from core.query.join_contract import JoinVerification, signature
from core.query.plan.resolve_fields import _requested_parent_name
from core.query.plan.resolve_tables import bound_column
from core.query.requested_entity import entity_reply_words
from core.query.spec import Dimension


def resolve(words, *, sampled=False, cover=1.0, unique=True, two_names=False, scoped=False):
    child = table("d.shipments", [column("department_ref", "string", "identifier")])
    label = column("caption", "string", "attribute").model_copy(
        update={"description": "A descriptive name or label for the department."}
    )
    fields = [column("id", "string", "identifier"), label]
    if two_names:
        fields.append(label.model_copy(update={"name": "caption_two"}))
    parent = table("d.departments", fields, key_columns=["id"], key_verified=True)
    rel = join(child.id, parent.id, ("department_ref", "id"))
    proof = JoinVerification(
        project_id="p",
        source_id="s",
        signature=signature(rel.pairs, []),
        measured_at=datetime.now(UTC),
        child_sampled=sampled,
        parent_complete=True,
    )
    rel = rel.model_copy(update={"verification": proof, "coverage": cover, "parent_unique": unique})
    s = snapshot([child, parent], [rel])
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
