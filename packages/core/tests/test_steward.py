from datetime import UTC, date, datetime

from knoria_core.analysis.athena import QueryResult
from knoria_core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from knoria_core.knowledge.steward import converse

SALES = TableKnowledge(
    id="dw.sales",
    source_id="s",
    database="dw",
    name="sales",
    role="event",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
    columns=[
        ColumnKnowledge(name="base_dt", type="string", role="time", partition_key=True),
        ColumnKnowledge(name="user_type_cd", type="string", role="code"),
        ColumnKnowledge(name="expt_yn", type="string", role="code", excludes_rows_when="Y"),
        ColumnKnowledge(name="guid", type="string", role="identifier"),
    ],
)
SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=3,
    created_at=datetime.now(UTC),
    analysis_runs=[],
    tables=[SALES],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[],
)


class ScriptedModel:
    """Bedrock converse that answers with the given replies, one per call."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def converse(self, **request):
        # As sent: the loop keeps appending to the same list.
        self.calls.append({**request, "messages": list(request["messages"])})
        content, stop = self.replies.pop(0)
        return {
            "output": {"message": {"role": "assistant", "content": content}},
            "stopReason": stop,
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


def tool(name: str, input: dict, id: str) -> dict:
    return {"toolUse": {"toolUseId": id, "name": name, "input": input}}


CHURNED = {
    "measures": [
        {"aggregation": "count_distinct", "table": "dw.sales", "column": "guid", "label": "이탈"}
    ],
    "filters": [{"table": "dw.sales", "column": "user_type_cd", "op": "=", "value": "CHURN"}],
}
TERM = {
    "kind": "term.add",
    "term": {
        "term": "이탈 유저",
        "meaning": "유저 유형이 CHURN인 유저",
        "refers": [{"table": "dw.sales", "column": "user_type_cd", "values": ["CHURN"]}],
        "source": "",
        "added_by": "",
        "added_at": "",
    },
}


def talk(model, message="이탈은 CHURN으로 세야 해요", transcript=()):
    sql: list[str] = []

    def run_sql(table: str, query: str) -> QueryResult:
        sql.append(query)
        return QueryResult(["m0"], [["0"]], 0)

    turn = converse(
        SNAPSHOT,
        list(transcript),
        message,
        client=model,
        model_id="m",
        run_sql=run_sql,
        today=date(2026, 7, 30),
        author="alice",
        source="chat:c1",
    )
    return turn, sql


def test_the_steward_measures_before_it_proposes_and_the_proposal_is_checked():
    model = ScriptedModel(
        ([tool("measure", CHURNED, "t1")], "tool_use"),
        ([tool("propose", {"summary": "이탈 유저 용어", "changes": [TERM]}, "t2")], "tool_use"),
        (
            [{"text": "CHURN으로 세면 0명이라 확인이 필요합니다. 용어는 제안해 두었습니다."}],
            "end_turn",
        ),
    )
    turn, sql = talk(model)

    # The measurement went through the compiler: SQL it wrote, not SQL the model wrote.
    assert len(sql) == 1 and "CHURN" in sql[0]
    assert [c.rows for c in turn.checks] == [[["0"]]]
    assert (turn.checks[0].label, turn.checks[0].columns) == ("이탈", ["이탈"])
    # The term is the person's, taught in this conversation.
    [change] = turn.proposal.changes
    assert (change.term.added_by, change.term.source) == ("alice", "chat:c1")
    assert turn.text.startswith("CHURN으로 세면 0명")
    # The knowledge and every rule leaving rows out go to the model once, cached.
    system = model.calls[0]["system"]
    assert system[1]["text"].startswith("KNOWLEDGE ") and "cachePoint" in system[2]
    assert '"excluded_from_every_figure": {"dw.sales": {"expt_yn": "Y"}}' in system[1]["text"]
    # The next turn continues from the whole exchange, tools included.
    assert [m["role"] for m in turn.transcript] == [
        "user",
        "assistant",
        "user",
        "assistant",
        "user",
        "assistant",
    ]


def test_a_proposal_that_does_not_fit_the_knowledge_goes_back_to_be_fixed():
    bad_metric = {
        "kind": "metric.add",
        "table": "dw.sales",
        "name": "churned",
        "definition": {"label": "이탈 유저 수", "aggregation": "sum", "target_column": "guid"},
    }
    model = ScriptedModel(
        ([tool("propose", {"summary": "x", "changes": [bad_metric]}, "t1")], "tool_use"),
        ([tool("look_up", {"kind": "table", "id": "dw.sales"}, "t2")], "tool_use"),
        ([{"text": "합계가 아니라 고유 개수로 다시 보겠습니다."}], "end_turn"),
    )
    turn, _ = talk(model)
    assert turn.proposal is None
    [first_result] = model.calls[1]["messages"][-1]["content"]
    assert first_result["toolResult"]["status"] == "error"
    looked = model.calls[2]["messages"][-1]["content"][0]["toolResult"]
    assert looked["content"][0]["json"]["id"] == "dw.sales"
