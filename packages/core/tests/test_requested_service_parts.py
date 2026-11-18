"""Explicitly requested services cannot disappear from a named multipart plan."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.knowledge.model import TermRef
from core.query.answer import answer
from core.query.requested_service import requested_service
from core.query.service_choice import asked_by_person
from core.query.spec import Clarification, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_requested_service import Model, known, spec

QUESTION = "Alpha와 Bravo의 단말 기록과 상태를 각각 알려줘"
PARTS = ["Alpha 단말 기록과 상태", "Bravo 단말 기록과 상태"]


def _answer(model, question=QUESTION, snapshot=None):
    def forbidden(*args, **kwargs):
        raise AssertionError("Planning must not query data before the scope selection")

    return answer(
        question,
        snapshot or known(),
        client=model,
        model_id="synthetic",
        run_sql=forbidden,
        today=date(2026, 10, 1),
        split=True,
    )


def test_an_omitted_requested_service_is_replanned_once_before_any_query():
    model = Model(
        QuerySpec(answerable=False, parts=["Alpha 기록", "Alpha 상태"]),
        QuerySpec(answerable=False, parts=PARTS),
    )
    result = _answer(model)
    # Run as all its parts, nothing asked (answer._split, 2026-11-19).
    assert result.status == "split" and result.scope_selection is None
    assert result.parts == PARTS
    assert len(model.calls) == 2
    assert "omit: Bravo" in str(model.calls[1]["messages"])


def test_a_repeated_omission_is_refused_instead_of_offering_an_incomplete_form():
    model = Model(QuerySpec(answerable=False, parts=["Alpha 기록", "Alpha 상태"]))
    result = _answer(model)
    assert result.status == "not_answerable"
    assert result.refusal.code == "service.scope_mismatch"
    assert result.scope_selection is None and result.parts == []
    assert len(model.calls) == 2


@pytest.mark.parametrize(
    "parts",
    [
        ["Alpha와 Bravo의 총 단말 수", "두 서비스의 상태 분포"],
        ["Alpha 기록 조회", "제공된 문서의 상태 설명 확인"],
        ["전체 단말 수", "상태별 단말 수"],
    ],
)
def test_generic_and_document_parts_are_not_guessed_to_omit_a_service(parts):
    snapshot = known()
    scope = requested_service(snapshot, QUESTION)
    assert scope.mismatch(snapshot, QuerySpec(answerable=False, parts=parts)) is None


def test_complete_named_plan_is_not_replanned():
    model = Model(QuerySpec(answerable=False, parts=PARTS))
    result = _answer(model)
    assert result.status == "split" and result.parts == PARTS
    assert len(model.calls) == 1


def test_an_existing_clarification_is_not_replaced_by_a_parts_coverage_guess():
    snapshot = known()
    scope = requested_service(snapshot, QUESTION)
    asking = QuerySpec(
        answerable=False,
        parts=["Alpha 기록", "Alpha 상태"],
        clarify=Clarification(kind="choice", term="해시", question="어느 해시입니까?"),
    )
    assert scope.mismatch(snapshot, asking) is None


def test_answerable_aggregate_keeps_the_existing_scope_rules():
    snapshot = known()
    scope = requested_service(snapshot, QUESTION)
    assert scope.mismatch(snapshot, spec("alpha")) is None


def test_a_selected_child_service_can_narrow_the_original_multi_service_request():
    snapshot = known()
    with asked_by_person(QUESTION + "\nAlpha 기록과 상태"):
        scope = requested_service(snapshot, "Alpha 기록과 상태")
    assert scope.names == ("Alpha",)
    assert (
        scope.mismatch(snapshot, QuerySpec(answerable=False, parts=["Alpha 기록", "Alpha 상태"]))
        is None
    )


def test_similar_service_names_do_not_cover_the_requested_service():
    snapshot = known()
    alpha = snapshot.terms[0]
    snapshot.terms.append(
        alpha.model_copy(
            update={
                "term": "Alphabet",
                "synonyms": [],
                "refers": [TermRef(table="d.shared")],
            }
        )
    )
    scope = requested_service(snapshot, "Alpha와 Bravo 기록")
    assert scope.names == ("Alpha", "Bravo")
    message = scope.mismatch(
        snapshot, QuerySpec(answerable=False, parts=["Alphabet 기록", "Bravo 기록"])
    )
    assert message is not None and "omit: Alpha" in message


def test_default_service_does_not_remove_an_explicitly_requested_peer():
    snapshot = known()
    default = snapshot.terms[0].model_copy(update={"term": "기본 서비스", "default_scope": True})
    snapshot.terms.append(default)
    scope = requested_service(snapshot, QUESTION)
    assert scope.names == ("Alpha", "Bravo")
    missing = scope.mismatch(
        snapshot, QuerySpec(answerable=False, parts=["Alpha 기록", "Alpha 상태"])
    )
    assert missing is not None and "omit: Bravo" in missing
    assert requested_service(snapshot, "단말 기록과 상태") is None


def test_regional_parts_do_not_stand_in_for_another_requested_service():
    snapshot = known()
    alpha_us = snapshot.tables[0].model_copy(update={"id": "d.alpha_us", "name": "alpha_us"})
    snapshot.tables.append(alpha_us)
    snapshot.terms[0].refers.append(TermRef(table="d.alpha_us"))
    scope = requested_service(snapshot, QUESTION)
    regional = QuerySpec(answerable=False, parts=["Alpha EU 기록", "Alpha US 기록"])
    assert "omit: Bravo" in scope.mismatch(snapshot, regional)
    alpha_only = requested_service(snapshot, "Alpha EU와 US 기록")
    assert alpha_only.mismatch(snapshot, regional) is None
    complete = QuerySpec(answerable=False, parts=["Alpha EU와 US 기록", "Bravo 기록"])
    assert scope.mismatch(snapshot, complete) is None
