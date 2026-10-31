import json
from datetime import date

import pytest

from core.query.answer import MOST_PARTS, Answer, _split
from core.query.scope_selection import EXPLICIT_PARTS, scope_selection, selected_parts
from core.query.spec import QuerySpec


def test_large_split_offers_saved_choices_without_changing_the_model_schema():
    parts = [f"Read scope {i}" for i in range(7)]
    result = _split(
        Answer(question="Compare requested scopes", status="running", knowledge_version=3),
        parts,
        True,
    )
    assert result.status == "needs_clarification"
    assert result.parts == []
    assert result.clarification.kind == "choice"
    assert result.scope_selection.max_selected == EXPLICIT_PARTS
    assert "7개 조회" in result.clarification.question
    assert "4가지 이하" not in result.message
    assert [p.index for p in result.scope_selection.parts] == list(range(7))
    assert [p.question for p in result.scope_selection.parts] == parts
    assert "scope_selection" not in json.dumps(QuerySpec.model_json_schema())
    assert scope_selection(result.question, 3, parts) == result.scope_selection
    assert scope_selection(result.question, 4, parts).id != result.scope_selection.id


def test_automatic_splits_keep_the_original_limit_and_legacy_shape():
    result = Answer(question="q", status="running", knowledge_version=1)
    offered = _split(result, [str(i) for i in range(MOST_PARTS)], True)
    assert offered.status == "split" and offered.scope_selection is None
    assert "scope_selection" not in offered.model_dump()
    too_many = _split(result, [str(i) for i in range(EXPLICIT_PARTS + 1)], True)
    assert too_many.status == "needs_clarification" and too_many.scope_selection is None
    assert "4가지 이하" in too_many.message
    assert scope_selection("q", 1, ["x" * 1001]) is None
    assert _split(result, [str(i) for i in range(7)], False).scope_selection is None


def test_selection_returns_saved_questions_in_saved_order_without_rewriting():
    selected = scope_selection("q", 1, [f"Read scope {i}" for i in range(7)])
    assert selected_parts(selected, selected.id, [6, 0, 3]) == [
        "Read scope 0",
        "Read scope 3",
        "Read scope 6",
    ]


@pytest.mark.parametrize("indices", [[], [-1], [7], [1, 1], [True], [1.0], ["1"], list(range(17))])
def test_only_distinct_offered_integer_indices_are_accepted(indices):
    selected = scope_selection("q", 1, [str(i) for i in range(7)])
    with pytest.raises(ValueError):
        selected_parts(selected, selected.id, indices)


def test_a_selection_from_another_offer_is_not_accepted():
    selected = scope_selection("q", 1, [str(i) for i in range(7)])
    with pytest.raises(ValueError):
        selected_parts(selected, "0" * 64, [0])


def test_model_proposed_long_split_reaches_the_answer_as_host_owned_selection():
    from core.query.answer import answer
    from packages.core.tests.test_service_choice import FakeModel, knowing

    parts = [f"Requested calculation {i}" for i in range(7)]
    result = answer(
        "Compare the requested calculations",
        knowing(),
        client=FakeModel(
            {"answerable": False, "parts": parts, "reason": "Independent calculations"}
        ),
        model_id="m",
        today=date(2026, 10, 30),
        run_sql=lambda *_args: pytest.fail("unselected parts must not execute"),
    )
    assert result.status == "needs_clarification"
    assert [part.question for part in result.scope_selection.parts] == parts


def legacy_overflow(parts=None):
    parts = parts or [f"Saved legacy query {i}" for i in range(5)]
    message = (
        "한 번에 4가지까지 나눠 답합니다. 먼저 알고 싶은 것을 "
        "4가지 이하로 물어 주세요: " + " / ".join(parts)
    )
    return {
        "question": "Original legacy request",
        "knowledge_version": 175,
        "status": "needs_clarification",
        "message": message,
        "parts": [],
        "spec": {"answerable": False, "parts": parts, "clarify": None},
        "clarification": {
            "kind": "choice",
            "term": "Original legacy request",
            "question": message,
            "options": [],
        },
    }


def test_exact_legacy_overflow_restores_saved_parts_without_mutating_input_or_words():
    raw = legacy_overflow()
    before = json.dumps(raw, ensure_ascii=False)
    restored = Answer.model_validate_json(before)
    assert [p.question for p in restored.scope_selection.parts] == raw["spec"]["parts"]
    assert (
        restored.scope_selection.id
        == scope_selection(raw["question"], 175, raw["spec"]["parts"]).id
    )
    assert restored.message == restored.clarification.question == raw["message"]
    assert json.dumps(raw, ensure_ascii=False) == before
    assert "scope_selection" not in raw


@pytest.mark.parametrize(
    "change",
    [
        {"status": "chat"},
        {"parts": ["already split"]},
        {"message": "Other clarification"},
        {"clarification": {"kind": "choice", "term": "Other term"}},
        {"clarification": {"kind": "term"}},
        {"clarification": {"options": [{"label": "Prefix match"}]}},
        {"clarification": {"question": "Use exact hash or prefix?"}},
        {"spec": {"clarify": {"kind": "choice", "term": "hash", "question": "Exact or prefix?"}}},
        {"spec": {"answerable": True}},
        {"spec": None},
    ],
)
def test_unrelated_clarifications_never_become_legacy_scope_choices(change):
    raw = legacy_overflow()
    for key, value in change.items():
        raw[key] = {**raw[key], **value} if isinstance(value, dict) else value
    assert Answer.model_validate(raw).scope_selection is None


@pytest.mark.parametrize("parts", [[str(i) for i in range(17)], ["x" * 1001] * 5, ["x"] * 4])
def test_legacy_recovery_keeps_current_selection_bounds(parts):
    assert Answer.model_validate(legacy_overflow(parts)).scope_selection is None


def test_legacy_recovery_preserves_an_existing_explicit_form():
    raw = legacy_overflow()
    existing = scope_selection("another saved basis", 1, ["first", "second"])
    raw["scope_selection"] = existing.model_dump()
    assert Answer.model_validate(raw).scope_selection == existing


def test_legacy_recovery_never_splits_delimiters_inside_a_saved_query():
    parts = ["Compare A / B within one scope", "two", "three", "four", "five"]
    restored = Answer.model_validate(legacy_overflow(parts))
    assert [part.question for part in restored.scope_selection.parts] == parts
