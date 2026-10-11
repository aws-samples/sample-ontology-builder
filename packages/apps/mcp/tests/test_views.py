import json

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
