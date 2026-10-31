import json

import pytest
from mcp_contract.views import answer_view


def question(rows, **answer):
    return {
        "id": "q",
        "status": "answered",
        "conversation_id": "c",
        "answer": {"columns": ["n"], "rows": rows, "knowledge_version": 3, **answer},
    }


def test_stored_rows_page_and_the_data_truncation_flag_remains_truthful():
    q = question([[str(i)] for i in range(250)])
    first = answer_view("p", q)
    second = answer_view("p", q, offset=first["next_offset"])
    assert len(first["rows"]) == 200 and first["next_offset"] == 200
    assert len(second["rows"]) == 50 and second["next_offset"] is None
    assert first["total_rows"] == second["total_rows"] == 250
    q["answer"]["notes"] = [{"code": "answer.truncated", "params": {"limit": 250}}]
    clipped = answer_view("p", q, offset=200)
    assert clipped["data_truncated"] and clipped["truncated"]
    assert clipped["total_rows"] is None
    # Not counted: said as more than shown, never their number as the count.
    assert "more than 250" in clipped["row_count"] and "250건 이상" in clipped["row_count"]
    q["answer"]["total_rows"] = 14_181
    counted = answer_view("p", q)
    assert counted["total_rows"] == 14_181 and counted["rows_available"] == 250
    assert "14,181 rows in all" in counted["row_count"]
    whole = answer_view("p", question([["1"]]))
    assert whole["total_rows"] == 1 and "row_count" not in whole


def test_wide_rows_do_not_exceed_the_response_budget_or_look_complete():
    q = question([["한" * 5000] * 80] * 20, columns=["column" * 100] * 80)
    found = answer_view("p", q)
    assert found["rows"] and found["preview_clipped"] and found["truncated"]
    assert len(json.dumps(found, ensure_ascii=False).encode()) < 96_000
    assert found["next_offset"] == 1


def test_evidence_and_split_ids_survive_the_mcp_view():
    q = question(
        [["12"]],
        evidence=[
            {
                "document_id": "d",
                "document": "Policy",
                "kind": "definition",
                "text": "Unique users",
                "quote": "Count once",
                "segment": 3,
            }
        ],
    )
    found = answer_view("p", q)
    assert found["evidence"][0]["quote"] == "Count once"
    q.update(status="split", parts=["q-a", "q-b"])
    found = answer_view("p", q)
    assert found["parts"] == ["q-a", "q-b"]
    assert "part ID" in found["next_action"]


def test_a_running_job_directs_the_agent_to_read_its_id():
    found = answer_view("p", {"id": "q", "status": "running", "conversation_id": "c"})
    assert "get_question" in found["next_action"]
    assert found["conversation_id"] == "c"


def test_a_fallback_result_does_not_claim_the_failed_specs_period_as_its_own():
    period = {"start": "2026-10-11", "end": "2026-10-11"}
    reads = [{"table": "shop.users", "key": "day", "start": "2026-07-03", "end": "2026-07-03"}]
    q = question(
        [["2026-07-03", "12"]],
        engine="direct",
        spec={"period": period},
        read={"periods": reads},
    )
    seen = answer_view("p", q)
    assert seen["period"] is None
    assert seen["partitions_read"] == reads
    q["answer"]["engine"] = "queryspec"
    assert answer_view("p", q)["period"] == period


def _planned(status: str) -> dict:
    measures = [{"label": f"서비스 {s} 단말 수"} for s in "ABCD"]
    return {
        "id": "q",
        "status": status,
        "conversation_id": "c",
        "answer": {
            "status": status,
            "spec": {"measures": measures},
            "message": "refused",
            "knowledge_version": 3,
        },
    }


def test_a_calculation_refused_names_the_figures_it_planned_for_an_answer_asking_apart():
    found = answer_view("p", _planned("not_answerable"))
    assert found["planned_figures"] == [f"서비스 {s} 단말 수" for s in "ABCD"]
    assert "every one" in found["next_action"]
    # Answered, nothing is owed; one figure planned is no set of parts.
    assert "planned_figures" not in answer_view("p", _planned("answered"))
    one = _planned("not_answerable")
    one["answer"]["spec"]["measures"] = one["answer"]["spec"]["measures"][:1]
    assert "planned_figures" not in answer_view("p", one)


def test_an_answer_names_the_figures_it_could_not_compute():
    q = question(
        [["3", "1", "3"]],
        columns=["B", "C", "D"],
        notes=[{"code": "across.figures_unmet", "params": {"figures": "A 단말 수"}}],
    )
    assert answer_view("p", q)["figures_not_computed"] == ["A 단말 수"]
    assert "figures_not_computed" not in answer_view("p", question([["1"]]))


def test_an_answer_from_one_service_of_several_names_the_others_for_the_agent():
    q = question(
        [["3"]],
        columns=["n"],
        notes=[{"code": "service.assumed", "params": {"service": "B", "others": "A, C"}}],
    )
    view = answer_view("p", q)
    assert view["services_not_read"] == ["A, C"]
    assert "each service" in view["next_action"]
    assert "services_not_read" not in answer_view("p", question([["1"]]))


def test_a_share_is_shown_to_the_agent_as_a_percentage_the_data_keeping_its_value():
    """A ratio answered as 0.3949 is written as 39.49% (flights 2026-10-23): the view an
    agent writes its words from shows a share's column as the screen does."""
    q = question([["0.3949"], [None]], columns=["비율"], column_readings=["percent"])
    found = answer_view("p", q)
    assert found["rows"] == [["39.49%"], [None]]
    assert found["column_readings"] == ["percent"]
    assert q["answer"]["rows"][0] == ["0.3949"]
    # Not a share: as it is.
    assert answer_view("p", question([["0.3949"]]))["rows"] == [["0.3949"]]


def scope_form(question_size=20):
    return {
        "id": "b" * 64,
        "parts": [
            {"index": index, "question": f"범위 {index}: " + "🙂" * question_size}
            for index in range(16)
        ],
        "max_selected": 16,
    }


def test_pending_scope_selection_keeps_every_saved_index_and_asks_for_the_user_choice():
    selection = scope_form()
    q = question(
        [],
        scope_selection=selection,
        clarification={"term": "", "question": "범위를 선택해 주세요.", "options": []},
        notes=[{"code": "service.assumed", "params": {"others": "A, B"}}],
    )
    q["status"] = "needs_clarification"
    found = answer_view("p", q)
    assert found["scope_selection"] == selection
    assert found["clarification"]["question"] == "범위를 선택해 주세요."
    assert "explicit choice" in found["next_action"]
    assert "scope_selection_id" in found["next_action"]
    assert "selected_parts" in found["next_action"]
    assert "remember false" in found["next_action"]
    # A generic next_action about other services must not bypass this user decision.
    assert "each service" not in found["next_action"]


def test_maximum_scope_form_fits_the_tool_budget_without_truncating_queries():
    selection = scope_form(question_size=990)
    q = question([], scope_selection=selection, message="조회할 범위를 선택해 주세요.")
    q["status"] = "needs_clarification"
    found = answer_view("p", q)
    assert len(json.dumps(found, ensure_ascii=False).encode()) < 96_000
    assert found["scope_selection"] == selection
    assert [part["index"] for part in found["scope_selection"]["parts"]] == list(range(16))


@pytest.mark.parametrize("status", ["running", "answered", "split", "failed", "cancelled"])
def test_old_scope_form_is_not_offered_after_the_question_leaves_clarification(status):
    q = question([], scope_selection=scope_form())
    q["status"] = status
    assert "scope_selection" not in answer_view("p", q)


def test_withheld_scope_selection_is_never_exposed_even_if_cached_answer_contains_it():
    q = question([], scope_selection=scope_form(), message="Private query scopes")
    q.update(status="needs_clarification", withheld="access.narrowed")
    found = answer_view("p", q)
    assert found["withheld"] == "access.narrowed"
    assert found["message"] == ""
    assert "scope_selection" not in found and "clarification" not in found
    assert "Private query scopes" not in json.dumps(found)


def test_scope_selection_is_not_inferred_from_prose():
    q = question([], message=json.dumps({"scope_selection": scope_form()}))
    q["status"] = "needs_clarification"
    assert "scope_selection" not in answer_view("p", q)
