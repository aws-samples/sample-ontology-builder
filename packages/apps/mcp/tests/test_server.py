import json

import anyio
import httpx
import pytest
from mcp_contract import server as mcp_server
from mcp_contract.api import KnoriaApi
from mcp_contract.client import refused
from mcp_contract.data import encoded, page
from mcp_contract.server import build_server

SNAPSHOT = {
    "version": 18,
    "tables": [
        {
            "id": "dw.sales",
            "label": "매출",
            "description": "결제 건별",
            "role": "event",
            "grain": "결제 1건",
            "columns": [
                {"name": "amt", "type": "double", "label": "금액", "role": "measure", "values": []}
            ],
        }
    ],
    "joins": [{"child_table": "dw.sales", "parent_table": "dw.users", "pairs": [["guid", "guid"]]}],
    "concepts": [{"name": "user", "label": "유저", "synonyms": ["회원"]}],
    "concept_relations": [{"subject": "payment", "object": "user", "label": "결제한 유저"}],
    "metrics": [
        {
            "id": "dw.sales.arppu",
            "label": "ARPPU",
            "description": "",
            "synonyms": ["객단가"],
            "table": "dw.sales",
            "aggregation": "sum",
            "target_column": "amt",
            "divide_by": "dw.sales.payers",
            "status": "valid",
        },
        {
            "id": "dw.sales.broken",
            "label": "x",
            "description": "",
            "synonyms": [],
            "table": "dw.sales",
            "aggregation": "sum",
            "target_column": "amt",
            "status": "invalid",
        },
    ],
    "terms": [{"term": "하늘별", "meaning": "PC_ASTRARI", "synonyms": []}],
}


def serve(questions):
    """The Knoria API: a question is running once, then answered or asked back."""
    seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, request.content))
        path = request.url.path
        if path == "/projects/p1/knowledge/pages":
            whole = {
                "snapshot": SNAPSHOT,
                "version": {"version": 18, "status": "published", "applied": "automatic"},
            }
            return httpx.Response(200, json=page("knowledge", encoded(whole), 0, ""))
        if path == "/projects":
            return httpx.Response(403, json={"detail": "이 작업을 할 권한이 없습니다."})
        if path == "/projects/p1/knowledge/decisions/definitions":
            return httpx.Response(200, json={"items": [], "total": 0})
        if request.method == "POST":
            return httpx.Response(202, json={"id": "q1", "status": "running"})
        return httpx.Response(200, json=questions.pop(0))

    client = httpx.AsyncClient(base_url="http://knoria", transport=httpx.MockTransport(handle))
    return build_server(KnoriaApi(client), wait_s=10), seen


def call(server, name, **arguments):
    result = anyio.run(server.call_tool, name, arguments)
    return result.structured_content or json.loads(result.content[0].text)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr("mcp_contract.server.POLL_S", 0)


def test_metrics_are_the_checked_ones_with_what_they_compute():
    server, _ = serve([])
    found = call(server, "list_metrics", project_id="p1")
    assert found["knowledge_version"] == 18
    assert found["metrics"] == [
        {
            "id": "dw.sales.arppu",
            "label": "ARPPU",
            "description": "",
            "synonyms": ["객단가"],
            "table": "dw.sales",
            "table_label": "매출",
            "computes": "sum(amt) / dw.sales.payers",
            "unverified": None,
            "definition_tool": "get_metric",
        }
    ]
    assert found["terms"][0]["term"] == "하늘별"
    defined = call(server, "get_metric", project_id="p1", metric_id="dw.sales.arppu")
    assert defined["definition"]["id"] == "dw.sales.arppu"
    assert defined["labels"] == {"table": "매출", "columns": {"amt": "금액"}}
    described = call(server, "describe_knowledge", project_id="p1")
    assert described["joins"] == [{"from": "dw.sales", "to": "dw.users", "on": [["guid", "guid"]]}]
    table = call(server, "describe_knowledge", project_id="p1", table="dw.sales")
    assert table["columns"][0]["label"] == "금액"


def test_a_question_is_answered_with_the_sql_knoria_compiled():
    answered = {
        "id": "q1",
        "status": "answered",
        "answer": {
            "columns": ["매출"],
            "rows": [["100"]],
            "sql": "SELECT sum(amt) FROM dw.sales",
            "notes": ["테스트 유저는 뺐습니다."],
            "message": "",
            "knowledge_version": 18,
        },
    }
    server, seen = serve([{"id": "q1", "status": "running"}, answered])
    found = call(server, "ask", project_id="p1", question="7월 매출")
    assert found["status"] == "answered"
    assert found["rows"] == [["100"]]
    assert found["sql"].startswith("SELECT")
    assert found["notes"] == ["테스트 유저는 뺐습니다."]
    assert json.loads(seen[0][2]) == {"question": "7월 매출"}


def test_asked_back_the_options_come_back_and_a_choice_is_a_reply():
    asked_back = {
        "id": "q1",
        "status": "needs_clarification",
        "answer": {
            "clarification": {
                "term": "하늘별",
                "question": "어느 게임인가요?",
                "options": [{"label": "아스트라리", "meaning": "PC_ASTRARI"}],
            },
            "message": "",
        },
    }
    server, seen = serve([asked_back, {"id": "q2", "status": "answered", "answer": {}}])
    found = call(server, "ask", project_id="p1", question="하늘별 매출")
    assert found["clarification"]["options"] == [
        {"option": 0, "label": "아스트라리", "meaning": "PC_ASTRARI"}
    ]
    replied = call(server, "reply", project_id="p1", question_id="q1", option=0)
    assert replied["status"] == "answered"
    assert (seen[-2][0], seen[-2][1], json.loads(seen[-2][2])) == (
        "POST",
        "/projects/p1/questions/q1/reply",
        {"option": 0, "remember": False},
    )


def test_what_the_person_may_not_do_is_said_not_hidden():
    server, _ = serve([])
    with pytest.raises(Exception, match="403"):
        call(server, "list_projects")


def test_an_answer_withheld_from_its_asker_comes_back_as_the_question_and_why():
    withheld = {
        "id": "q1",
        "status": "answered",
        "question": "7월 매출",
        "answer": None,
        "error": "",
        "withheld": "access.narrowed",
    }
    server, _ = serve([withheld])
    found = call(server, "ask", project_id="p1", question="7월 매출")
    assert found["question_id"] == "q1"
    assert found["status"] == "answered"
    assert found["message"] == ""
    assert found["withheld"] == "access.narrowed"
    assert not {"rows", "sql", "evidence", "notes", "knowledge_added"} & found.keys()


def test_a_tool_whose_api_does_not_answer_ends_at_its_time_limit(monkeypatch):
    """The limit is the one test of time here (conftest leaves the others none): the API
    never answers, and the tool says it reached its limit instead of waiting on."""

    class Silent:
        async def get(self, path, params=None):
            await anyio.sleep_forever()

        async def post(self, path, body):
            await anyio.sleep_forever()

    monkeypatch.setattr(mcp_server, "TOOL_SECONDS", 0.05)
    with pytest.raises(Exception, match="took too long") as raised:
        call(build_server(Silent(), wait_s=0), "get_question", project_id="p1", question_id="q1")
    # Said with its status, so a first-party client tells the model what happened (a
    # search past its limit, 2026-10-28), not a service failure.
    said = refused(str(raised.value))
    assert said.status == 504 and "took too long" in said.detail
