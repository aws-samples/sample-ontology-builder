"""An agent's final words never say the rows shown of a cut result as its count
(agent_counts with result_claims.count_held). Synthetic results."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from mcp_contract.views import answer_view

from application.questions.agent_counts import row_cuts, sections_held
from application.questions.agent_loop import AgentLoop, ModelReply
from application.questions.agent_models import AgentLimits, AgentTurn
from application.questions.agent_words import untrusted
from application.questions.question_store import AnsweredScope
from core.query.firewall import EVERYTHING

LIMITS = AgentLimits(context_bytes=60_000, result_bytes=24_000, model_calls=6, tool_calls=6)


def cut_view(total=None, shown=1000, question_id="question-1"):
    """The tool view of a stored answer cut at `shown` rows (counted `total`, or not)."""
    answer = {
        "columns": ["단말 ID"],
        "rows": [[f"d{i}"] for i in range(shown)],
        "notes": [{"code": "answer.truncated", "params": {"limit": shown}}],
        **({"total_rows": total} if total is not None else {}),
    }
    return answer_view("p", {"id": question_id, "status": "answered", "answer": answer})


def results(*views):
    return [
        {
            "role": "user",
            "content": [
                {"toolResult": {"toolUseId": f"r{i}", "content": [{"text": untrusted(v)}]}}
                for i, v in enumerate(views)
            ],
        }
    ]


def test_a_cut_result_is_read_with_its_count_or_as_more_than_shown():
    cuts = row_cuts(results(cut_view(), cut_view(14_181, question_id="question-2")))
    assert cuts == {"question-1": (1000, None), "question-2": (1000, 14_181)}
    whole = answer_view("p", {"id": "q", "status": "answered", "answer": {"rows": [["a"]]}})
    assert row_cuts(results(whole)) == {}


def test_each_section_is_held_to_the_cut_results_it_cites():
    cuts = {"question-1": (1000, None), "question-2": (1000, 14_181)}
    sections = [
        {"text": "KAI 단말이 **1,000건**입니다.", "references": [{"id": "question-1"}]},
        {"text": "KME 단말은 1,000대입니다.", "references": [{"id": "question-2"}]},
        {"text": "자료에는 1,000건이라고 적혀 있습니다.", "references": [{"id": "doc-1"}]},
    ]
    held = sections_held(sections, cuts)
    assert [s["text"] for s in held] == [
        "KAI 단말이 **1,000건 이상**입니다.",
        "KME 단말은 14,181대입니다.",
        "자료에는 1,000건이라고 적혀 있습니다.",
    ]


def tool_use(name, id, arguments=None):
    return {"toolUse": {"toolUseId": id, "name": name, "input": arguments or {}}}


def loop_for(model, data):
    async def nothing(*_):
        pass

    async def schemas():
        return []

    async def execute(turn, call):
        return data

    loop = AgentLoop(
        SimpleNamespace(cancel_children=lambda *_: None, settle=lambda turn: turn),
        model,
        SimpleNamespace(schemas=schemas, execute=execute),
    )
    loop.check = nothing
    loop.checkpoint = nothing
    now = datetime.now(UTC)
    turn = AgentTurn(
        id="t",
        project_id="p",
        user="owner",
        request_id="request-00000001",
        conversation_id="c",
        question="9월에 접속하지 않은 단말",
        model_id="fake",
        created_at=now,
        deadline=now + timedelta(minutes=5),
        scope=AnsweredScope.of(EVERYTHING),
        status="running",
        limits=LIMITS,
    )
    return loop, turn


class Says:
    """A model that asks one data question, then answers in its own words."""

    def __init__(self, words):
        self.words, self.calls = words, 0

    async def complete(self, model_id, messages, tools, output_tokens):
        self.calls += 1
        if self.calls == 1:
            return ModelReply(content=[tool_use("ask", "call-1", {"question": "q"})])
        return ModelReply(content=[{"text": self.words}])


def test_the_final_text_never_says_the_rows_shown_as_the_count():
    for view, said in (
        (cut_view(), "단말이 1,000건 이상입니다. 처음 1,000건만 표에 있습니다."),
        (cut_view(14_181), "단말이 14,181건입니다. 처음 1,000건만 표에 있습니다."),
    ):
        loop, turn = loop_for(Says("단말이 1,000건입니다. 처음 1,000건만 표에 있습니다."), view)
        asyncio.run(loop._run(turn))
        assert turn.status == "completed", turn.error
        assert turn.text.startswith(said), turn.text
