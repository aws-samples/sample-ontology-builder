from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from application.analysis.deadlines import PART_WAITING_DEADLINE, QUESTION_DEADLINE
from application.analysis.deadlines import question as settle
from application.questions.question_intake import ClarificationReply
from application.questions.question_store import Question, stored_json


@pytest.mark.parametrize(
    "fields",
    [
        {"selected_parts": []},
        {"selected_parts": [True]},
        {"selected_parts": [1.0]},
        {"selected_parts": ["1"]},
        {"selected_parts": [-1]},
        {"selected_parts": [1, 1]},
        {"selected_parts": list(range(17))},
        {"selected_parts": None},
        {"option": 0},
        {"text": "0, 1"},
        {"text": ""},
        {"remember": True},
        {"scope_selection_id": None},
        {"scope_selection_id": "other"},
    ],
)
def test_scope_reply_is_typed_atomic_and_cannot_teach_a_term(fields):
    with pytest.raises(ValidationError):
        ClarificationReply.model_validate(
            {"scope_selection_id": "a" * 64, "selected_parts": [0, 1], **fields}
        )


def test_existing_reply_shapes_remain_valid():
    assert ClarificationReply(option=1).selected_parts is None
    assert ClarificationReply(text="my meaning", remember=True).scope_selection_id is None
    assert ClarificationReply(
        scope_selection_id="a" * 64, selected_parts=[0, 6]
    ).selected_parts == [0, 6]


def test_only_explicit_later_parts_receive_a_longer_waiting_budget():
    now = datetime.now(UTC)
    ordinary = Question(
        id="q",
        project_id="p",
        question="q",
        asked_by="u",
        status="running",
        parent_id="parent",
        asked_at=now - PART_WAITING_DEADLINE - timedelta(seconds=1),
    )
    explicit = ordinary.model_copy(update={"part_index": 12})
    assert settle(ordinary, now).status == "failed"
    assert settle(explicit, now).status == "running"
    assert Question.model_validate_json(stored_json(explicit)).part_index == 12
    running = explicit.model_copy(
        update={"started_at": now - QUESTION_DEADLINE - timedelta(seconds=1)}
    )
    assert settle(running, now).status == "failed"
