import json

from core.knowledge.model import TermRef
from core.query.partitioned_scope import payload, resolved_clarification
from core.query.spec import Clarification, Option
from packages.core.tests.test_family_partitions import JP, KR, knowing


def asking(column=None):
    return Clarification(
        kind="choice",
        term="region",
        question="Which region?",
        options=[Option(label=id, refers=[TermRef(table=id, column=column)]) for id in (KR, JP)],
    )


def test_approved_partition_scope_is_provided_before_interpretation_and_not_asked_again():
    known = knowing()
    assert set(payload(known)["approved_partitioned_scopes"][0]) == {KR, JP}
    resolved = resolved_clarification(known, "주문 합계", asking(), [])
    assert resolved is not None
    data = json.loads(resolved.split("Resolved scope: ")[1])
    assert data["combined"]
    picked = resolved_clarification(known, "주문 합계", asking(), [KR])
    data = json.loads(picked.split("Resolved scope: ")[1])
    assert data["selected_tables"] == [KR] and not data["combined"]


def test_a_customer_choice_and_an_unapproved_family_are_not_resolved_by_table_existence():
    assert resolved_clarification(knowing(), "어느 고객?", asking("user_id"), []) is None
    assert resolved_clarification(knowing(partitioned=()), "주문 합계", asking(), []) is None
