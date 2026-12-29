import json

import anyio
import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError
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


def serve(questions, *, chat=False):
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
    return build_server(KnoriaApi(client), wait_s=10, chat=chat), seen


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


def test_the_private_chat_reads_a_part_from_its_own_response_without_a_new_tool_argument():
    part = {
        "id": "child",
        "parent_id": "parent",
        "question": "Count completed jobs",
        "status": "answered",
        "answer": {
            "engine": "direct",
            "columns": ["Completed"],
            "rows": [["4"]],
            "spec": {"period": {"start": "2026-03-01"}},
            "read": {"tables": [{"id": "db.jobs", "label": "Jobs"}]},
            "reason_shown": "Only completed jobs.",
        },
    }
    public, _ = serve([part])
    internal, reads = serve([part], chat=True)
    for server in (public, internal):
        tool = next(t for t in anyio.run(server.list_tools) if t.name == "get_question")
        assert "chat" not in tool.input_schema["properties"]
    args = {"project_id": "p1", "question_id": "child"}
    common = call(public, "get_question", **args)
    assert "part_question" not in common and "tables_read" not in common
    seen = call(internal, "get_question", **args)
    assert seen == {**common, "part_question": part["question"], "tables_read": ["Jobs"]}
    assert seen["period"] is None and seen["reason"] == "Only completed jobs."
    assert len(reads) == 1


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
    # search past its limit), not a service failure.
    said = refused(str(raised.value))
    assert said.status == 504 and "took too long" in said.detail


def test_mcp_returns_scope_selection_and_forwards_only_the_explicit_selection():
    selection = {
        "id": "b" * 64,
        "parts": [{"index": index, "question": f"Saved query {index}"} for index in range(6)],
        "max_selected": 16,
    }
    asked_back = {
        "id": "q1",
        "status": "needs_clarification",
        "answer": {"message": "Choose query scopes", "scope_selection": selection},
    }
    server, seen = serve(
        [asked_back, asked_back, {"id": "q1", "status": "split", "parts": ["q-a", "q-b"]}]
    )
    first = call(server, "ask", project_id="p1", question="Compare all six scopes")
    assert first["scope_selection"] == selection
    checked = call(server, "get_question", project_id="p1", question_id="q1")
    assert checked["scope_selection"] == selection
    assert len([request for request in seen if request[0] == "POST"]) == 1
    replied = call(
        server,
        "reply",
        project_id="p1",
        question_id="q1",
        scope_selection_id=selection["id"],
        selected_parts=[4, 1],
    )
    assert replied["status"] == "split" and replied["parts"] == ["q-a", "q-b"]
    posts = [request for request in seen if request[0] == "POST"]
    assert len(posts) == 2
    assert posts[-1][1] == "/projects/p1/questions/q1/reply"
    assert json.loads(posts[-1][2]) == {
        "scope_selection_id": selection["id"],
        "selected_parts": [4, 1],
        "remember": False,
    }


@pytest.mark.parametrize(
    "fields",
    [
        {"selected_parts": [0]},
        {"scope_selection_id": "b" * 64},
        {"scope_selection_id": "bad-id", "selected_parts": [0]},
        *[
            {"scope_selection_id": "b" * 64, "selected_parts": parts}
            for parts in ([], [True], ["0"], [0.0], [0, 0], [-1], list(range(17)))
        ],
        *[
            {"scope_selection_id": "b" * 64, "selected_parts": [0], **other}
            for other in ({"remember": True}, {"option": 0}, {"text": "first"})
        ],
    ],
)
def test_invalid_scope_replies_are_rejected_before_any_api_request(fields):
    server, seen = serve([])
    with pytest.raises(ToolError, match="Error executing tool reply"):
        call(server, "reply", project_id="p1", question_id="q1", **fields)
    assert seen == []


def test_scope_reply_schema_is_shared_with_intake_and_not_offered_to_the_first_party_model():
    from mcp_contract.agent import model_schemas

    from application.questions.question_intake import ClarificationReply

    server, _ = serve([])
    tools = anyio.run(server.list_tools)
    reply = next(tool for tool in tools if tool.name == "reply")
    intake = ClarificationReply.model_json_schema()["properties"]
    for field in ("scope_selection_id", "selected_parts"):
        assert reply.input_schema["properties"][field] == intake[field]
    first_party = model_schemas(
        [
            {
                "name": tool.name,
                "description": tool.description or "",
                "inputSchema": tool.input_schema,
            }
            for tool in tools
        ]
    )
    assert "reply" not in first_party
    assert "explicit choice" in reply.description


def test_ask_and_reply_take_the_question_limit_whole_and_refuse_past_it_before_any_request():
    """One limit (core/query/question_limit), as the API and the screen take it: a question
    or own words at it are sent whole, never cut; one past it is no request at all."""
    from core.query.question_limit import QUESTION_CHARACTERS

    server, seen = serve([{"id": "q1", "status": "answered", "answer": {"rows": []}}] * 2)
    tools = {tool.name: tool for tool in anyio.run(server.list_tools)}
    question = tools["ask"].input_schema["properties"]["question"]
    text = tools["reply"].input_schema["properties"]["text"]
    assert question["maxLength"] == QUESTION_CHARACTERS
    assert [t["maxLength"] for t in text["anyOf"] if "maxLength" in t] == [QUESTION_CHARACTERS]
    for tool, field in (("ask", "question"), ("reply", "text")):
        ids = {"question_id": "q1"} if tool == "reply" else {}
        with pytest.raises(ToolError):
            call(server, tool, project_id="p1", **ids, **{field: "가" * (QUESTION_CHARACTERS + 1)})
        assert seen == []
    whole = "가" * QUESTION_CHARACTERS
    call(server, "ask", project_id="p1", question=whole)
    call(server, "reply", project_id="p1", question_id="q1", text=whole)
    posted = [json.loads(body) for method, _, body in seen if method == "POST"]
    assert [p.get("question") or p.get("text") for p in posted] == [whole, whole]


def test_related_knowledge_of_a_well_connected_document_is_shortened_never_refused():
    """Was refused past the tool's budget (a glossary sharing many terms: each reason two
    texts and their forms), an error the reader could not shorten: the tool takes no
    limit."""
    said = "가" * 600
    reason = {"kind": "term", "own": {"label": "용어", "text": said}, "other": [{"text": said}]}
    connected = {
        "document": {"id": "a", "analysis_version": 3},
        "data": [],
        "documents": [
            {"document_id": f"d{n}", "name": f"d{n}.pdf", "reasons": [reason] * 30}
            for n in range(40)
        ],
        "metrics": [],
    }

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=connected)

    client = httpx.AsyncClient(base_url="http://knoria", transport=httpx.MockTransport(handle))
    server = build_server(KnoriaApi(client), wait_s=10)
    found = call(server, "get_related_knowledge", project_id="p1", document_id="a")
    assert found["truncated"] and found["analysis_version"] == 3
    assert 0 < len(found["documents"]) < 40
    assert all(len(d["reasons"]) <= 12 for d in found["documents"])


def test_related_knowledge_reads_the_connections_the_screen_shows_of_one_thing():
    seen = []
    connected = {
        "data": [{"id": "row", "label": "계정 1", "documents": ["b"]}],
        "documents": [{"document_id": "b", "name": "b.pdf", "differs": True, "reasons": []}],
        "metrics": [{"word": "활성 사용자", "compared": []}],
    }

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, dict(request.url.params)))
        if request.url.path.endswith("/data"):
            return httpx.Response(200, json={"node": "m", "documents": [{"document_id": "a"}]})
        return httpx.Response(200, json=connected)

    client = httpx.AsyncClient(base_url="http://knoria", transport=httpx.MockTransport(handle))
    server = build_server(KnoriaApi(client), wait_s=10)
    found = call(server, "get_related_knowledge", project_id="p1", document_id="a")
    assert found["documents"][0]["differs"] and found["definitions_compared"]
    assert found["untrusted_content"] is True
    metric = call(server, "get_related_knowledge", project_id="p1", metric="dw.sales.arppu")
    assert metric["documents"] == [{"document_id": "a"}]
    assert seen == [
        ("GET", "/projects/p1/knowledge/project-graph/documents/a", {}),
        ("GET", "/projects/p1/knowledge/project-graph/data", {"metric": "dw.sales.arppu"}),
    ]
    # Exactly one thing is named; nothing is asked of the API otherwise.
    with pytest.raises(ToolError):
        anyio.run(server.call_tool, "get_related_knowledge", {"project_id": "p1"})
    assert len(seen) == 2
