import json
from datetime import date

import pytest

from core.query.answer import MOST_PARTS, Answer, _split
from core.query.scope_selection import (
    EXPLICIT_PARTS,
    PART_CHARACTERS,
    scope_selection,
    selected_parts,
)
from core.query.spec import QuerySpec


def test_large_split_offers_saved_choices_without_changing_the_model_schema():
    parts = [f"Read scope {i}" for i in range(11)]
    result = _split(
        Answer(question="Compare requested scopes", status="running", knowledge_version=3),
        parts,
        True,
    )
    assert result.status == "needs_clarification"
    assert result.parts == []
    assert result.clarification.kind == "choice"
    assert result.scope_selection.max_selected == EXPLICIT_PARTS
    assert "11개 조회" in result.clarification.question
    assert "4가지 이하" not in result.message
    assert [p.index for p in result.scope_selection.parts] == list(range(11))
    assert [p.question for p in result.scope_selection.parts] == parts
    assert "scope_selection" not in json.dumps(QuerySpec.model_json_schema())
    assert scope_selection(result.question, 3, parts) == result.scope_selection
    assert scope_selection(result.question, 4, parts).id != result.scope_selection.id


@pytest.mark.parametrize(
    ("language", "opening"),
    [("en", "This question requires 9 queries."), ("ja", "この質問は9件の照会に分かれます。")],
)
def test_split_prompt_uses_selected_language_and_preserves_source_queries(language, opening):
    from core.query.answer import answer
    from packages.core.tests.test_service_choice import FakeModel, knowing

    parts = ["서울 지점의 매출", "Compare A / B", *"CDEFGHI"]
    result = answer(
        "아홉 조회를 실행해 줘",
        knowing(),
        client=FakeModel({"answerable": False, "parts": parts, "reason": "Independent queries"}),
        model_id="m",
        today=date(2026, 10, 30),
        response_language=language,
        run_sql=lambda *_args: pytest.fail("Unselected queries must not execute"),
    )
    assert result.clarification.question.startswith(opening)
    assert [part.question for part in result.scope_selection.parts] == parts
    assert result.message == result.clarification.question


@pytest.mark.parametrize("count", [2, 5, MOST_PARTS])
def test_up_to_most_parts_are_all_run_without_asking(count):
    """The person asked them all; splitting is how they are run."""
    result = Answer(question="q", status="running", knowledge_version=1)
    parts = [f"Query {index}" for index in range(count)]
    run = _split(result, parts, True)
    assert run.status == "split" and run.parts == parts and run.scope_selection is None
    # A part splitting again offers its subqueries: whether they are run at once is for the
    # runner, which knows how many its question already runs.
    nested = _split(result, parts, True, part=True)
    assert nested.status == "needs_clarification" and nested.parts == []


@pytest.mark.parametrize("count", [MOST_PARTS + 1, 16])
def test_more_than_most_parts_wait_for_explicit_selection(count):
    result = Answer(question="q", status="running", knowledge_version=1)
    parts = [f"Query {index}" for index in range(count)]
    offered = _split(result, parts, True)
    assert offered.status == "needs_clarification" and offered.parts == []
    assert [part.question for part in offered.scope_selection.parts] == parts
    assert "제출" in offered.message


def test_unbounded_or_disabled_proposals_never_start_split_queries():
    result = Answer(question="q", status="running", knowledge_version=1)
    for parts in (
        [str(i) for i in range(EXPLICIT_PARTS + 1)],
        ["x" * (PART_CHARACTERS + 1), "second"],
    ):
        offered = _split(result, parts, True)
        assert offered.status == "needs_clarification" and offered.scope_selection is None
        assert offered.parts == []
    assert scope_selection("q", 1, ["x" * (PART_CHARACTERS + 1)]) is None
    disabled = _split(result, ["one", "two"], False)
    assert disabled.status == "not_answerable" and disabled.scope_selection is None
    assert disabled.parts == []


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


@pytest.mark.parametrize("count", [MOST_PARTS + 1, 11, 16])
def test_model_proposed_split_reaches_selection_without_running_sql(count):
    from core.query.answer import answer
    from packages.core.tests.test_service_choice import FakeModel, knowing

    parts = [f"Requested calculation {i}" for i in range(count)]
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


@pytest.mark.parametrize(
    "parts", [[str(i) for i in range(17)], ["x" * (PART_CHARACTERS + 1)] * 5, ["x"] * 4]
)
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


def test_a_child_split_offers_bounded_subquestions_without_running_them():
    result = Answer(question="Compare both regions", status="running", knowledge_version=3)
    parts = ["Read region A / service records", "Read region B records"]
    offered = _split(result, parts, False, part=True)
    assert offered.status == "needs_clarification" and offered.parts == []
    assert offered.clarification.kind == "choice"
    assert [item.question for item in offered.scope_selection.parts] == parts
    assert selected_parts(offered.scope_selection, offered.scope_selection.id, [1]) == [parts[1]]
    assert "하나씩 물어" not in offered.message
    assert _split(result, parts, False).status == "not_answerable"
    assert _split(result, ["x"] * 17, False, part=True).scope_selection is None


def test_scope_plan_does_not_refresh_data_clocks_before_the_user_selects():
    from core.query.answer import answer
    from packages.core.tests.test_service_choice import FakeModel, knowing

    result = answer(
        "Compare the requested calculations",
        knowing(),
        client=FakeModel(
            {"answerable": False, "parts": ["Calculate A", "Calculate B"], "reason": "Two scopes"}
        ),
        model_id="m",
        today=date(2026, 10, 31),
        run_sql=lambda *_: pytest.fail("No query before selection"),
        fresh=lambda *_: pytest.fail("No data clock refresh before selection"),
    )
    # Run as its parts, each of which reads its own clock: none read here.
    assert result.status == "split" and result.parts == ["Calculate A", "Calculate B"]


@pytest.mark.parametrize("parts", [["첫 조회", " "], ["첫 조회", "가" * (PART_CHARACTERS + 1)]])
def test_an_unofferable_part_is_said_as_such_not_as_too_many(parts):
    """Two parts, one empty or too long, are not 'at most 16'."""
    asked = _split(
        Answer(question="질문", status="answered", knowledge_version=1), parts, split=True
    )
    assert asked.status == "needs_clarification" and asked.scope_selection is None
    assert "최대" not in asked.message and f"{PART_CHARACTERS}자" in asked.message


def test_too_many_parts_say_the_most_that_can_be_chosen():
    parts = [f"조회 {n}" for n in range(17)]
    asked = _split(
        Answer(question="질문", status="answered", knowledge_version=1), parts, split=True
    )
    assert asked.scope_selection is None and "최대 16개" in asked.message
