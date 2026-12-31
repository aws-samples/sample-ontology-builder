"""A turn whose question has a data part keeps room for it (else ten document calls used
up the turn, the wrap-up dropped the data question, and the answer said the data was never
read). Synthetic tools and a scripted model."""

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_agent_context import answered, loop_for, tool_use

from application.questions.agent_loop import (
    DOCUMENTS_SPENT,
    WRAP_UP,
    WRAP_UP_UNASKED,
    ModelReply,
    spent,
)
from application.questions.agent_models import AgentLimits

ASK = {"toolSpec": {"name": "ask", "inputSchema": {"json": {"type": "object"}}}}
COMPOSE = {"toolSpec": {"name": "compose_answer", "inputSchema": {"json": {"type": "object"}}}}
DEFAULT = AgentLimits(context_bytes=160_000)


def said(messages, text):
    return any(b.get("text") == text for b in messages[-1]["content"])


class DocumentReader:
    """Searches the documents and reads four evidence records each response, whatever the
    turn has left; asks the data part only when told the documents are spent (`obeys`;
    else it explores the knowledge on) or, `ask_at_wrap_up`, when told to wrap up."""

    def __init__(self, obeys=True, ask_at_wrap_up=False):
        self.obeys, self.ask_at_wrap_up = obeys, ask_at_wrap_up
        self.calls = 0
        self.told: list[str] = []

    async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
        self.calls += 1
        n = self.calls
        asked = any(
            b.get("toolUse", {}).get("name") == "ask" for m in messages for b in m["content"]
        )
        if forced:
            self.told.append("forced")
            return ModelReply(content=[tool_use("compose_answer", f"compose-{n}", {"s": 1})])
        if said(messages, WRAP_UP) or said(messages, WRAP_UP_UNASKED):
            self.told.append("wrap_up" if said(messages, WRAP_UP) else "wrap_up_unasked")
            if self.ask_at_wrap_up and not asked:
                return ModelReply(content=[tool_use("ask", f"ask-{n}", {"question": "q"})])
            return ModelReply(content=[{"text": "정리한 답입니다."}])
        if said(messages, DOCUMENTS_SPENT) or "documents_spent" in self.told:
            self.told.append("documents_spent")
            if self.obeys and not asked:
                return ModelReply(content=[tool_use("ask", f"ask-{n}", {"question": "q"})])
            if not self.obeys:
                # It reads the project's knowledge instead, until it is told to wrap up.
                return ModelReply(content=[tool_use("explore_project_knowledge", f"k-{n}")])
        else:
            self.told.append("")
        return ModelReply(
            content=[
                tool_use("search_documents", f"search-{n}", {"query": "q"}),
                *(tool_use("get_document_evidence", f"ev-{n}-{i}", {"id": i}) for i in range(4)),
            ]
        )


def reader_turn(model, limits=DEFAULT):
    loop, turn = loop_for(model, limits)

    async def schemas():
        return [ASK, COMPOSE]

    async def execute(turn, call):
        if call.name == "ask":
            return answered("Red의 라이선스는 Setup Edition 3개입니다.", rows=2)
        if call.name == "compose_answer":
            return {"status": "grounded_answer", "sections": [], "message": "자료로 정리한 답."}
        id = f"guide-{call.id}"
        turn.source_revisions[id] = {"analysis_version": 1}
        return {"status": "completed", "matches": [{"document_id": id, "document_name": "안내서"}]}

    loop.tools.schemas, loop.tools.execute = schemas, execute
    return loop, turn


def asks(turn):
    return [c for c in turn.calls if c.name == "ask"]


def test_the_documents_leave_room_for_the_data_question():
    model = DocumentReader()
    loop, turn = reader_turn(model)
    asyncio.run(loop._run(turn))
    assert turn.status == "completed", turn.error
    # Told once the documents were spent, it asked the data part, then answered.
    assert "documents_spent" in model.told and len(asks(turn)) == 1
    assert turn.documents_spent
    # No document call ran after the documents were spent: the turn's last response wrote
    # its answer, from both.
    names = [c.name for c in turn.calls]
    assert names[names.index("ask") + 1 :] == ["compose_answer"]
    assert turn.text == "자료로 정리한 답."
    assert turn.model_calls <= DEFAULT.model_calls and spent(turn) <= DEFAULT.tool_calls


def test_an_evidence_batch_is_one_call():
    model = DocumentReader()
    loop, turn = reader_turn(model)
    asyncio.run(loop._run(turn))
    reads = [c for c in turn.calls if c.name == "get_document_evidence"]
    searches = [c for c in turn.calls if c.name == "search_documents"]
    # Each response's four reads counted as one call: more were read than the limit.
    assert len(reads) == 4 * len(searches) and len(turn.calls) > DEFAULT.tool_calls
    composed = [c for c in turn.calls if c.name == "compose_answer"]
    assert spent(turn) == 2 * len(searches) + len(asks(turn)) + len(composed)


def test_a_data_question_called_at_the_wrap_up_is_kept_when_no_data_was_read():
    model = DocumentReader(obeys=False, ask_at_wrap_up=True)
    loop, turn = reader_turn(model)
    asyncio.run(loop._run(turn))
    assert turn.status == "completed", turn.error
    assert "wrap_up_unasked" in model.told and len(asks(turn)) == 1
    # Answered from the data it read, not "not checked".
    assert "Red의 라이선스" in json.dumps(turn.messages, ensure_ascii=False)


def test_a_turn_that_has_its_data_reads_documents_on_to_its_limit():
    class AskedFirst(DocumentReader):
        async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
            if self.calls == 0:
                self.calls += 1
                return ModelReply(content=[tool_use("ask", "ask-0", {"question": "q"})])
            return await super().complete(model_id, messages, tools, output_tokens, forced=forced)

    model = AskedFirst()
    loop, turn = reader_turn(model)
    asyncio.run(loop._run(turn))
    assert turn.status == "completed", turn.error
    assert "documents_spent" not in model.told and not turn.documents_spent


def test_a_turn_wrapped_up_before_its_data_question_is_told_it_may_still_ask():
    """Live A/B (tool_calls 3): one response of two document calls reached the wrap-up at
    once, before the documents' share could be said, and the model, told to call no tool,
    composed without the data."""

    class Lister(DocumentReader):
        async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
            if self.calls == 0:
                self.calls += 1
                self.told.append("")
                return ModelReply(
                    content=[tool_use("list_documents", "l-0"), tool_use("search_documents", "s-0")]
                )
            return await super().complete(model_id, messages, tools, output_tokens, forced=forced)

    model = Lister(obeys=False, ask_at_wrap_up=True)
    loop, turn = reader_turn(model, AgentLimits(context_bytes=160_000, model_calls=4, tool_calls=3))
    asyncio.run(loop._run(turn))
    assert turn.status == "completed", turn.error
    assert model.told[1] == "wrap_up_unasked" and len(asks(turn)) == 1
    assert "Red의 라이선스" in json.dumps(turn.messages, ensure_ascii=False)
    # Once the data was asked, the wrap-up is the plain one.
    assert "wrap_up" in model.told[2:] or "forced" in model.told[2:]


class OneBatch:
    """Three document calls and an ask in one response (`ask_last`: the ask after them),
    then a compose."""

    def __init__(self, ask_last=True):
        self.ask_last, self.calls = ask_last, 0

    async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
        self.calls += 1
        if self.calls == 1:
            docs = [
                tool_use("list_document_collections", "collections"),
                tool_use("list_documents", "documents"),
                tool_use("search_documents", "search", {"query": "guide"}),
            ]
            ask = tool_use("ask", "data", {"question": "q"})
            return ModelReply(content=[*docs, ask] if self.ask_last else [ask, *docs])
        return ModelReply(content=[tool_use("compose_answer", f"compose-{self.calls}", {"s": 1})])


def test_the_data_question_is_admitted_wherever_the_response_puts_it():
    """Three document calls before the ask at a limit of three
    dropped the ask, and with it the response: the turn failed on its tool limit."""
    for ask_last in (True, False):
        loop, turn = reader_turn(
            OneBatch(ask_last), AgentLimits(context_bytes=160_000, model_calls=5, tool_calls=3)
        )
        asyncio.run(loop._run(turn))
        assert turn.status == "completed", (ask_last, turn.error)
        assert len(asks(turn)) == 1


class ComposesThenSearches:
    """Asks a split data question (its parts answered, no message: rows only), composes,
    and after the coverage review's repair request searches on instead of composing."""

    def __init__(self):
        self.calls = 0

    async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
        self.calls += 1
        if self.calls == 1:
            return ModelReply(content=[tool_use("ask", "data", {"question": "q"})])
        if self.calls == 2:
            return ModelReply(content=[tool_use("compose_answer", "compose-2", {"s": 1})])
        return ModelReply(content=[tool_use("search_documents", f"s-{self.calls}", {"query": "q"})])


def split_rows():
    part = {"status": "answered", "message": "", "columns": ["type", "n"], "rows": [["A", "3"]]}
    return {"status": "split", "message": "", "part_results": [part, dict(part)]}


def test_a_coverage_repair_that_cannot_land_answers_with_the_composed_answer():
    """The data was asked, the first compose was cleared by the coverage
    repair, the repair's compose did not land within the model calls, and the turn
    failed "모델 호출 한도" with nothing said."""
    loop, turn = reader_turn(
        ComposesThenSearches(), AgentLimits(context_bytes=160_000, model_calls=4, tool_calls=12)
    )
    executed = loop.tools.execute

    async def execute(turn, call):
        if call.name == "ask":
            return split_rows()
        return await executed(turn, call)

    async def coverage(turn):
        return {"state": "partial", "requirements": [{"requested": "좌석 수", "status": "missing"}]}

    loop.tools.execute, loop.review_coverage = execute, coverage
    asyncio.run(loop._run(turn))
    assert turn.status == "completed", turn.error
    assert turn.text.startswith("자료로 정리한 답.")
    assert "아직 확인하지 못한 요청: 좌석 수" in turn.text


def test_a_data_answer_in_rows_alone_is_gathered():
    from application.questions.agent_context import gathered
    from application.questions.agent_words import untrusted

    result = {"toolResult": {"toolUseId": "a", "content": [{"text": untrusted(split_rows())}]}}
    messages = [{"role": "user", "content": [result]}]
    assert gathered(messages) == ["- type: A, n: 3"]


def test_the_documents_leave_room_for_the_coverage_repair_too():
    model = DocumentReader()
    loop, turn = reader_turn(model)

    async def coverage(turn):
        return {"state": "complete", "requirements": []}

    loop.review_coverage = coverage
    asyncio.run(loop._run(turn))
    plain = DocumentReader()
    loop2, turn2 = reader_turn(plain)
    asyncio.run(loop2._run(turn2))
    # Told one response earlier when a repair may need one.
    assert model.told.index("documents_spent") == plain.told.index("documents_spent") - 1


def test_a_split_shows_its_answered_parts_with_the_part_that_asks():
    """One part answered (Greece 9,034), the other asked which metric: the turn showed
    only the ask and dropped the answered part. Both are shown."""

    class AsksOnce:
        async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
            return ModelReply(content=[tool_use("ask", "data", {"question": "q"})])

    loop, turn = reader_turn(AsksOnce())
    answered = {"status": "answered", "message": "", "columns": ["국가", "n"],
                "rows": [["Greece", "9034"]]}  # fmt: skip
    which = "'등록 단말 수'은(는) 어느 지표로 볼까요?"
    asking = {"status": "needs_clarification", "message": "", "clarification": {"question": which}}

    async def execute(turn, call):
        return {"status": "split", "message": "", "part_results": [answered, asking]}

    loop.tools.execute = execute
    asyncio.run(loop._run(turn))
    assert turn.status == "completed", turn.error
    assert turn.text == "- 국가: Greece, n: 9034\n\n'등록 단말 수'은(는) 어느 지표로 볼까요?"


def test_an_answer_whose_sections_came_as_text_is_not_written_again():
    """The final answer's sections came as one JSON text and its flag as "false": both were
    refused by their types, and the whole answer was written once more (2026-12-31)."""
    sections = [{"text": "[1] 좌석은 3개입니다.", "references": ["question-1"]}]
    written = {"sections": json.dumps(sections, ensure_ascii=False), "procedure_asked": "false"}
    declared = {
        "type": "object",
        "properties": {
            "sections": {"type": "array", "items": {"type": "object"}},
            "procedure_asked": {"type": "boolean"},
        },
    }

    class WritesText:
        async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
            return ModelReply(content=[tool_use("compose_answer", "composed", dict(written))])

    loop, turn = reader_turn(WritesText())
    ran = []

    async def schemas():
        return [{"toolSpec": {"name": "compose_answer", "inputSchema": {"json": declared}}}]

    async def execute(turn, call):
        ran.append(call.arguments)
        return {"status": "grounded_answer", "sections": [], "message": "좌석은 3개입니다."}

    loop.tools.schemas, loop.tools.execute = schemas, execute
    asyncio.run(loop._run(turn))
    assert turn.status == "completed", turn.error
    assert ran == [{"sections": sections, "procedure_asked": False}] and turn.model_calls == 1
    # The turn's own transcript keeps what the model wrote.
    (use,) = [b["toolUse"] for m in turn.messages for b in m["content"] if "toolUse" in b]
    assert use["input"] == written


def test_a_repair_call_that_fails_answers_with_the_composed_answer():
    """The repair's model call timed out: the turn failed, the answer composed before it
    lost. It answers with the composed answer."""

    class RepairTimesOut:
        def __init__(self):
            self.calls = 0

        async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
            self.calls += 1
            if self.calls == 1:
                return ModelReply(content=[tool_use("ask", "data", {"question": "q"})])
            if self.calls == 2:
                return ModelReply(content=[tool_use("compose_answer", "composed", {"s": 1})])
            raise TimeoutError("provider read timeout")

    loop, turn = reader_turn(
        RepairTimesOut(), AgentLimits(context_bytes=160_000, model_calls=6, tool_calls=12)
    )

    async def coverage(turn):
        return {"state": "partial", "requirements": [{"requested": "좌석 수", "status": "missing"}]}

    loop.review_coverage = coverage
    asyncio.run(loop._run(turn))
    assert turn.status == "completed", turn.error
    assert turn.text.startswith("자료로 정리한 답.") and "좌석 수" in turn.text

    # Before any compose, a failure still fails the turn.
    class FailsAtOnce:
        async def complete(self, *args, **kwargs):
            raise TimeoutError("provider read timeout")

    loop, turn = reader_turn(FailsAtOnce())
    asyncio.run(loop._run(turn))
    assert turn.status == "failed"


def test_what_the_turn_answered_before_a_later_ask_is_shown_with_it():
    """Two regions' figures read, then a third data question asked which region: the ask
    alone was the turn's answer, the two figures lost (2026-11-30). Both stay beside it."""

    class AsksTwice:
        def __init__(self):
            self.calls = 0

        async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
            self.calls += 1
            return ModelReply(content=[tool_use("ask", f"data{self.calls}", {"question": "q"})])

    loop, turn = reader_turn(AsksTwice())
    eu = {"status": "answered", "message": "EU: 잔여 236개", "columns": [], "rows": []}
    us = {"status": "answered", "message": "US: 잔여 1,428개", "columns": [], "rows": []}
    which = "어느 리전에서 볼까요?"
    asking = {"status": "needs_clarification", "message": "", "clarification": {"question": which}}
    results = iter([{"status": "split", "message": "", "part_results": [eu, us]}, asking])

    async def execute(turn, call):
        return next(results)

    loop.tools.execute = execute
    asyncio.run(loop._run(turn))
    assert turn.status == "completed", turn.error
    assert turn.text == "EU: 잔여 236개\n\nUS: 잔여 1,428개\n\n어느 리전에서 볼까요?"
