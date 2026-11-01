"""Legacy empty/doubted results remain diagnostic, not proof of data absence."""

from copy import deepcopy

import pytest
from mcp_contract.views import answer_view

from core.query.answer import UNRESOLVED_EMPTY, Answer, unresolved_empty_answer

SQL = "SELECT d.id FROM demo.uploads u LEFT JOIN demo.devices d ON u.device_id=d.id"


def stored(**changes):
    answer = {
        "question": "Show devices including those with no uploads.",
        "status": "answered",
        "engine": "queryspec",
        "knowledge_version": 1,
        "sql": SQL,
        "columns": ["Device"],
        "rows": [],
        "total_rows": 0,
        "fallthrough": [
            {
                "engine": "queryspec",
                "kind": "doubted",
                "sql": SQL,
                "difference": "other",
                "stated": "including those with no uploads",
                "reason": "The selected root can omit devices without uploads.",
            }
        ],
        "evidence": [
            {
                "document_id": "definition",
                "document": "Device guide",
                "kind": "definition",
                "text": "Uploads are optional.",
                "quote": "Uploads are optional.",
                "segment": 1,
                "about": "",
            }
        ],
        **changes,
    }
    return {"id": "q", "question": answer["question"], "status": "answered", "answer": answer}


def test_legacy_doubted_empty_has_a_refusal_and_no_trusted_zero_without_mutating_storage():
    question = stored()
    before = deepcopy(question)
    view = answer_view("p", question)
    assert view["status"] == "not_answerable"
    assert view["refusal"]["code"] == UNRESOLVED_EMPTY
    assert "확정할 수 없습니다" in view["message"]
    assert "not a confirmed zero" in view["row_count"]
    assert "Do not claim" in view["next_action"]
    assert view["rows"] == [] and view["rows_available"] == 0
    assert view["total_rows"] is None
    assert view["sql"] == SQL and view["evidence"] == question["answer"]["evidence"]
    assert question == before


def test_newly_guarded_and_legacy_results_expose_the_same_safe_mcp_view():
    question = stored()
    guarded = unresolved_empty_answer(Answer.model_validate(question["answer"]))
    updated = {**question, "status": guarded.status, "answer": guarded.model_dump(mode="json")}
    assert answer_view("p", question) == answer_view("p", updated)


@pytest.mark.parametrize(
    "changes",
    [
        {"fallthrough": []},
        {"rows": [["0"]]},
        {"rows": [["device-1"]]},
        {"engine": "direct"},
        {"sql": "SELECT id FROM demo.devices"},
    ],
)
def test_normal_empty_zero_and_repaired_answers_keep_their_original_view(changes):
    question = stored(**changes)
    view = answer_view("p", question)
    assert view["status"] == "answered"
    assert view["rows"] == question["answer"]["rows"]
    assert view["total_rows"] == len(view["rows"])
    assert "refusal" not in view and "row_count" not in view


def test_withholding_precedes_legacy_review_projection():
    question = stored()
    question["withheld"] = "access.narrowed"
    view = answer_view("p", question)
    assert view["withheld"] == "access.narrowed" and view["message"] == ""
    assert "sql" not in view and "evidence" not in view and "refusal" not in view
    assert "total_rows" not in view


@pytest.mark.parametrize("status", ["running", "cancelled", "failed"])
def test_a_legacy_answer_never_overrides_the_questions_current_status(status):
    question = stored()
    question["status"] = status
    assert answer_view("p", question)["status"] == status


@pytest.mark.parametrize(
    "history",
    [
        [{"engine": "direct", "kind": "empty"}],
        [{"engine": "future", "kind": "future_kind", "extra": {"new": True}}],
        [None, "old diagnostic", {}, {"engine": "direct"}],
        {"engine": "direct", "kind": "empty"},
        "old diagnostic",
    ],
)
def test_partial_and_future_diagnostics_do_not_break_an_existing_read(history):
    question = stored(fallthrough=history)
    before = deepcopy(question)
    view = answer_view("p", question)
    assert view["status"] == "answered" and view["total_rows"] == 0
    assert "refusal" not in view
    assert question == before


def test_missing_review_text_and_bad_unrelated_metadata_do_not_hide_a_current_doubt():
    question = stored(
        fallthrough=[
            None,
            {
                "engine": "queryspec",
                "kind": "doubted",
                "sql": SQL,
                "stated": {"future": "shape"},
                "shown": {"unrecognized": True},
            },
            {"engine": "future", "kind": "future_kind"},
        ]
    )
    before = deepcopy(question)
    view = answer_view("p", question)
    assert view["status"] == "not_answerable" and view["total_rows"] is None
    assert view["refusal"]["code"] == UNRESOLVED_EMPTY
    assert question == before


def test_cancel_requested_precedes_legacy_review_projection():
    question = stored()
    question["cancel_requested"] = True
    view = answer_view("p", question)
    assert view["cancel_requested"] is True and view["status"] == "answered"
    assert "refusal" not in view
