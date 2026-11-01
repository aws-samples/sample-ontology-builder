import json

import pytest

from application.questions.answer_scope import within_scope
from application.questions.question_store import (
    AnsweredScope,
    InMemoryQuestionRepository,
    Question,
    as_served,
    stored_json,
)
from core.query.firewall import EVERYTHING, DataScope
from core.query.spec import QuerySpec
from packages.application.tests.test_answer_scope import LEGACY, SALES, answered, kept_to


def private_words():
    return answered(
        f"SELECT n FROM {SALES}",
        reason_shown="private source commentary",
        message="private source message",
        spec=QuerySpec(answerable=True, reason="private planning"),
    ).model_copy(update={"answered_within": AnsweredScope.of(EVERYTHING)})


def test_partial_redaction_has_a_stable_opaque_scope_while_rows_stay_readable():
    question = private_words()
    first = within_scope(question, kept_to(SALES, "dw.other"), LEGACY)
    second = within_scope(question, kept_to("DW.OTHER", "DW.SALES"), LEGACY)
    assert first.withheld == "" and first.answer.rows == [["4242"]]
    assert first.answer.reason_shown == "" and first.answer.message == ""
    assert len(first.projection_scope) == 64
    assert first.projection_scope == second.projection_scope
    assert "private" not in first.model_dump_json()
    assert question.projection_scope == ""
    assert "projection_scope" not in question.model_dump()
    assert within_scope(question, EVERYTHING, LEGACY) is question
    changed = within_scope(question, kept_to(SALES), LEGACY)
    assert changed.projection_scope != first.projection_scope


def test_a_noop_served_copy_keeps_storage_protection_without_a_public_marker():
    question = private_words().model_copy(update={"status": "running", "answer": None})
    first = within_scope(question, kept_to(SALES), LEGACY)
    assert first.projection_scope == "" and "projection_scope" not in first.model_dump()
    assert first._served
    with pytest.raises(ValueError, match="not written"):
        stored_json(first)


def test_a_serialized_partial_projection_is_never_mistaken_for_a_stored_question():
    served = within_scope(private_words(), kept_to(SALES), LEGACY)
    restored = Question.model_validate_json(served.model_dump_json())
    assert not restored._served and restored.projection_scope == served.projection_scope
    with pytest.raises(ValueError, match="not written"):
        stored_json(restored)
    with pytest.raises(ValueError, match="not written"):
        InMemoryQuestionRepository().put(restored)


def test_other_served_annotations_neither_invent_nor_remove_a_redaction_marker():
    question = private_words()
    annotated = as_served(question, {"verified_id": "annotation"})
    assert not annotated.projection_scope
    served = within_scope(question, kept_to(SALES), LEGACY)
    later = as_served(served, {"verified_id": "annotation"})
    assert later.projection_scope == served.projection_scope
    assert within_scope(served, kept_to(SALES), LEGACY).projection_scope == served.projection_scope


def test_denied_columns_and_no_star_are_part_of_effective_projection_identity():
    question = private_words()
    scopes = [
        DataScope(tables=frozenset({SALES})),
        DataScope(tables=frozenset({SALES}), denied_columns=frozenset({f"{SALES}.other"})),
        DataScope(tables=frozenset({SALES}), no_star=frozenset({SALES})),
    ]
    shown = [within_scope(question, scope, LEGACY) for scope in scopes]
    assert all(not q.withheld and q.answer.rows == [["4242"]] for q in shown)
    assert len({q.projection_scope for q in shown}) == 3
    assert all(json.loads(q.model_dump_json())["projection_scope"] for q in shown)


def test_evidence_only_redaction_is_tagged_even_when_answer_scope_is_still_covered():
    from core.documents.evidence import DocumentEvidence

    scope = kept_to(SALES)
    question = answered(
        f"SELECT n FROM {SALES}",
        evidence=[
            DocumentEvidence(
                document_id="private-doc",
                document="private",
                kind="fact",
                text="private fact",
                quote="private fact",
                segment=1,
                about="count",
            )
        ],
    ).model_copy(update={"answered_within": AnsweredScope.of(scope)})
    served = within_scope(question, scope, LEGACY)
    assert served.projection_scope and not served.withheld
    assert served.answer.rows == question.answer.rows and served.answer.evidence == []
