import json
from copy import deepcopy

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


def _disputed():
    sql = "SELECT private_total FROM sales"
    note = dict(
        engine="direct", kind="doubted", code="part.unconfirmed", sql=sql, reason="private input"
    )
    child = question(
        [["645.13"], ["654.32"]],
        engine="direct",
        sql=sql,
        message="private total",
        reason_shown="private formula",
        evidence=[{"quote": "private source"}],
        read={"tables": [{"label": "private table"}]},
        fallthrough=[None, note, {"kind": "unknown"}],
    )
    child.update(parent_id="parent", question="private question")
    return child


@pytest.mark.parametrize("chat", [False, True])
def test_a_disputed_comparison_is_no_evidence_on_any_page_or_later_turn(chat):
    from application.questions.agent_figures import earlier_results, stored_table

    child = _disputed()
    before = deepcopy(child)
    for offset in (0, 1):
        assert answer_view("p", child, offset=offset, limit=1, chat=chat) == {
            "project_id": "p",
            "question_id": "q",
            "conversation_id": "c",
            "status": "unverified",
            "message": "",
            "unconfirmed": True,
        }
    assert earlier_results("p", [child], 8000) == []
    assert stored_table("p", child) is None
    assert child == before


@pytest.mark.parametrize(
    "change",
    [
        {"engine": "queryspec"},
        {"sql": "SELECT corrected FROM sales"},
        {"kind": "failed"},
        {"code": "part.unverified"},
        {"sql": ""},
        {"sql": None},
    ],
)
def test_only_the_warning_for_the_statement_in_use_blocks_reuse(change):
    child = _disputed()
    child["answer"]["fallthrough"][1].update(change)
    for chat in (False, True):
        view = answer_view("p", child, chat=chat)
        assert view["status"] == "answered" and view["rows"] == child["answer"]["rows"]
        assert "unconfirmed" not in view


def test_same_id_and_sql_after_correction_are_read_from_the_current_answer():
    child = _disputed()
    assert answer_view("p", child)["status"] == "unverified"
    child["answer"].update(rows=[["650.00"]], fallthrough=[])
    assert answer_view("p", child)["rows"] == [["650.00"]]


def test_a_dispute_does_not_override_withholding_or_cancellation():
    child = _disputed()
    for change in (
        {"withheld": "source.access"},
        {"cancel_requested": True},
        {"status": "cancelled"},
    ):
        view = answer_view("p", {**child, **change}, chat=True)
        assert view.items() >= change.items()
        assert view["status"] == change.get("status", "answered")
        assert "unconfirmed" not in view and "rows" not in view
        assert "private" not in json.dumps(view)


def test_a_running_job_directs_the_agent_to_read_its_id():
    found = answer_view("p", {"id": "q", "status": "running", "conversation_id": "c"})
    assert "get_question" in found["next_action"]
    assert found["conversation_id"] == "c"


@pytest.mark.parametrize(
    "change",
    [
        {"withheld": "access.narrowed"},
        {"projection_scope": "masked"},
        {"cancel_requested": True},
        {"status": "cancelled"},
        {"status": "running"},
        {"parent_id": ""},
        {"question": ""},
    ],
)
def test_no_part_context_is_restored_for_a_restricted_or_ineligible_child(change):
    child = question(
        [["2"]], read={"tables": [{"label": "Private labels"}]}, question="Private original"
    )
    child.update(parent_id="parent", question="Private question")
    child.update(change)
    normal = answer_view("p", child)
    assert answer_view("p", child, chat=True) == normal
    assert "Private" not in json.dumps(normal)


@pytest.mark.parametrize("long", [False, True])
def test_the_chat_budget_keeps_the_part_question_explanation_and_rows_ahead_of_large_sql(long):
    from application.questions.agent_context import model_result, size

    parts = []
    for i in range(4):
        words = f"조건 {i}의 작업 수 " + ("긴 질문 " * 600 if long else "")
        child = question(
            [[str(i)]],
            sql="SELECT " + "x" * 6000,
            reason_shown=f"조건 {i}의 완료 작업만 포함. " + "설명 " * (600 if long else 80),
            read={"tables": [{"label": "작업"}]},
        )
        child.update(id=f"item-{i}", parent_id="parent", question=words)
        parts.append(answer_view("p", child, chat=True))
    value = {"status": "split", "part_results": parts}
    shown = model_result(value, 12_000)
    assert size(shown) <= 12_000 and len(shown["part_results"]) == len(parts)
    for part, source in zip(shown["part_results"], parts, strict=True):
        assert part["rows"] == source["rows"] and part["columns"] == source["columns"]
        assert part["tables_read"] == ["작업"]
        for field in ("part_question", "reason"):
            if long:
                assert part[field].startswith(source[field][:120])
            else:
                assert part[field] == source[field]
        assert source["sql"].endswith("x" * 6000)
    assert any(c["at"].endswith(".sql") for c in shown["host_truncated"]["cuts"])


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
    """A ratio answered as 0.3949 is written as 39.49%: the view an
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
    # A generic next_action about other services must not bypass the person's choice.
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
