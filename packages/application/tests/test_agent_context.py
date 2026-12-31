"""The agent transcript's size budget (agent_context): results cut by structure and said
where, older results compacted with their references, and a turn past its bound answered
from the data answers it gathered rather than failed."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from application.questions.agent_choices import asked_back, grounds, grounds_of
from application.questions.agent_context import (
    KEPT_REASON,
    KEPT_ROWS,
    KEPT_ROWS_BYTES,
    compact,
    gathered,
    model_result,
    whole,
)
from application.questions.agent_loop import WRAP_UP, AgentLoop, ModelReply
from application.questions.agent_models import AgentLimits, AgentTurn
from application.questions.agent_words import tool_results, untrusted
from application.questions.question_store import AnsweredScope
from core.query.firewall import EVERYTHING


def documents(count, prefix="doc"):
    return {
        "status": "completed",
        "documents": [
            {
                "id": f"{prefix}-{i}",
                "name": f"안내서 {i}.pdf",
                "media_type": "application/pdf",
                "summary": "설명 " * 60,
            }
            for i in range(count)
        ],
    }


def answered(message, rows=300):
    return {
        "status": "answered",
        "question_id": "question-1",
        "uri": "knoria://projects/p/questions/question-1",
        "message": message,
        "columns": ["name", "devices"],
        "rows": [[f"항목 {i}", str(i)] for i in range(rows)],
        "sql": "SELECT 1",
    }


def batch(*results, start=0):
    return {
        "role": "user",
        "content": [
            {"toolResult": {"toolUseId": f"r{start + i}", "content": [{"text": untrusted(r)}]}}
            for i, r in enumerate(results)
        ],
    }


def size(value):
    return len(json.dumps(value, ensure_ascii=False).encode())


def test_a_long_list_keeps_its_head_as_data_and_says_where_it_was_cut():
    full = documents(80)
    shown = model_result(full, 12_000)
    assert size(shown) <= 12_000
    # Still data, not an encoded string: what the model reads keeps its ids.
    kept = shown["documents"]
    assert 0 < len(kept) < 80 and kept[0]["id"] == "doc-0"
    assert shown["host_truncated"]["cuts"] == [{"at": "documents", "kept": len(kept), "of": 80}]
    # An option of clarify may stand for any document the model was shown.
    assert set(grounds_of(shown)) == {d["id"] for d in kept}
    clarify = {
        "kind": "choice",
        "term": "자료",
        "question": "어느 자료인가요?",
        "options": [{"label": d["name"], "description": "자료", "ref": d["id"]} for d in kept[:2]],
    }
    assert not isinstance(asked_back(clarify, [batch(shown)], []), str)


def test_a_long_text_is_cut_at_its_end_and_a_small_result_is_untouched():
    long = {"status": "read", "text": "가" * 20_000, "document_id": "doc-1"}
    shown = model_result(long, 6_000)
    assert size(shown) <= 6_000 and shown["text"].startswith("가") and shown["text"][-1] == "…"
    (cut,) = shown["host_truncated"]["cuts"]
    assert cut["at"] == "text" and cut["of_chars"] == 20_000
    assert cut["kept_chars"] == len(shown["text"]) - 1
    assert shown["document_id"] == "doc-1" and shown["status"] == "read"
    small = {"status": "completed", "items": [1, 2]}
    assert model_result(small, 6_000) is small


def test_a_data_answer_keeps_its_status_resource_and_message_when_its_rows_are_cut():
    shown = model_result(answered("모두 300개입니다."), 4_000)
    assert size(shown) <= 4_000
    assert shown["status"] == "answered" and shown["uri"].endswith("question-1")
    assert shown["message"] == "모두 300개입니다."
    assert {"at": "rows", "kept": len(shown["rows"]), "of": 300} in shown["host_truncated"]["cuts"]


def told(index, notes, rows=2):
    """A part's answer: a few figures, and the notes and SQL that explain them."""
    return {
        "status": "answered",
        "question_id": f"part-{index}",
        "uri": f"knoria://projects/p/questions/part-{index}",
        "message": "",
        "columns": ["trade", "gap"],
        "rows": [[f"T{index}-{i}", "1.22"] for i in range(rows)],
        "sql": "SELECT trade, gap FROM trades " * 20,
        "notes": [{"code": "text", "text": f"{index}.{n} " + "설명 " * 60} for n in range(notes)],
    }


def split(*parts):
    return {"status": "split", "question_id": "question-1", "uri": "u", "part_results": [*parts]}


def test_a_split_question_keeps_every_parts_figures_when_its_notes_make_the_room():
    """The last part's two rows went with it, while the notes of the others stayed: the
    model read that part again, three calls more (2026-12-22)."""
    full = split(told(1, 3), told(2, 9), told(3, 12))
    assert size(full) > 8_000
    shown = model_result(full, 8_000)
    assert size(shown) <= 8_000
    assert [p["rows"] for p in shown["part_results"]] == [p["rows"] for p in full["part_results"]]
    cuts = shown["host_truncated"]["cuts"]
    assert cuts and {c["at"].split(".")[-1] for c in cuts} == {"notes"}
    assert {c["at"].split(".")[0] for c in cuts} <= {"part_results[1]", "part_results[2]"}


def test_rows_are_cut_only_when_what_explains_them_does_not_make_the_room():
    explained = {**answered("", rows=60), "notes": told(1, 12)["notes"]}
    room = size({**explained, "notes": []}) + 1_000
    shown = model_result(explained, room)
    assert size(shown) <= room and shown["rows"] == explained["rows"]
    assert [c["at"] for c in shown["host_truncated"]["cuts"]] == ["notes"]
    # More rows than fit however little is said of them: the rows are cut, the notes stay.
    many = {**explained, "rows": [[f"항목 {i}", str(i)] for i in range(2_000)]}
    shown = model_result(many, 12_000)
    assert size(shown) <= 12_000 and shown["notes"] == many["notes"]
    assert [c["at"] for c in shown["host_truncated"]["cuts"]] == ["rows"]


def test_a_part_is_left_out_only_when_nothing_else_is_left_to_cut():
    full = split(*(told(i, 1, rows=1) for i in range(12)))
    shown = model_result(full, 2_000)
    assert size(shown) <= 2_000 and shown["status"] == "split"
    parts = shown["part_results"]
    assert 0 < len(parts) < 12 and parts[0]["question_id"] == "part-0"
    assert {"at": "part_results", "kept": len(parts), "of": 12} in shown["host_truncated"]["cuts"]


def test_compaction_starts_from_the_oldest_result_and_keeps_references_and_answers():
    messages = [
        {"role": "user", "content": [{"text": "질문"}]},
        batch(answered("프로파일은 30개입니다."), start=0),
        batch(model_result(documents(40, "old"), 12_000), start=1),
        batch(model_result(documents(40, "new"), 12_000), start=2),
    ]
    read = grounds(messages)
    before = size(messages)
    saved = compact(messages, 1, keep_last=True)
    # Only as much as asked: the oldest result alone was compacted.
    first = next(tool_results(messages[1:2]))
    assert saved > 0 and first["compacted_by_host"] and first["message"] == "프로파일은 30개입니다."
    assert not next(tool_results(messages[2:3])).get("compacted_by_host")
    compact(messages, before, keep_last=True)
    assert not next(tool_results(messages[3:])).get("compacted_by_host")
    older = next(tool_results(messages[2:3]))
    assert older["compacted_by_host"] and older["kept_refs"][0]["label"] == "안내서 0.pdf"
    # A compacted result still grounds the options a later clarify offers.
    assert grounds(messages) == read
    assert gathered(messages) == ["프로파일은 30개입니다."]
    # Compacting again changes nothing: a rewritten prefix stays as it is.
    compact(messages, before, keep_last=False)
    settled = json.dumps(messages, ensure_ascii=False)
    assert compact(messages, before, keep_last=False) == 0
    assert json.dumps(messages, ensure_ascii=False) == settled


def licenses():
    """A small data answer as an `ask` returns it: two rows, their labels, no message."""
    return {
        **answered("", rows=0),
        "columns": ["라이선스 종류", "라이선스 종류 이름", "라이선스 상태"],
        "rows": [
            ["PER_DEVICE_PLUS", "단말 단위로 쓰는 Setup Edition 라이선스", "ACTIVE"],
            ["PER_SEAT", "사용자 seat 단위로 쓰는 Dynamic Edition 라이선스", "ACTIVE"],
        ],
        "rows_available": 2,
        "total_rows": 2,
        "notes": [{"code": "text", "text": "설명 " * 200}],
    }


def test_a_small_data_answer_keeps_its_rows_while_documents_are_compacted_first():
    """A 2-row answer compacted to its row count left the composed answer saying it
    could not see the rows it had fetched: the data's rows stay while documents go first."""
    messages = [
        {"role": "user", "content": [{"text": "질문"}]},
        batch(licenses(), start=0),
        batch(model_result(documents(40, "old"), 12_000), start=1),
        batch(model_result(documents(40, "new"), 12_000), start=2),
    ]
    data_before = size(next(tool_results(messages[1:2])))
    # Enough to need the data answer compacted too, not its rows.
    over = size(messages) - 6_000
    saved = compact(messages, over, keep_last=False)
    assert saved >= over
    kept = next(tool_results(messages[1:2]))
    assert kept["compacted_by_host"] and kept["total_rows"] == 2
    assert kept["rows"] == licenses()["rows"] and kept["columns"] == licenses()["columns"]
    assert size(kept) < data_before  # its notes and SQL went
    assert all(r["compacted_by_host"] for r in tool_results(messages[2:]))


def test_the_rows_kept_go_too_when_nothing_else_is_left_to_compact():
    messages = [
        {"role": "user", "content": [{"text": "질문"}]},
        batch(licenses(), start=0),
        batch(model_result(documents(40, "old"), 12_000), start=1),
    ]
    # Short of the goal but within the bound (nothing needed): the rows stay.
    compact(messages, size(messages), keep_last=False, needed=0)
    assert next(tool_results(messages[1:2]))["rows"] == licenses()["rows"]
    compact(messages, size(messages), keep_last=False)
    kept = next(tool_results(messages[1:2]))
    assert kept["compacted_by_host"] and kept["total_rows"] == 2
    assert "rows" not in kept and "columns" not in kept
    # Settled: compacting again changes nothing.
    settled = json.dumps(messages, ensure_ascii=False)
    assert compact(messages, size(messages), keep_last=False) == 0
    assert json.dumps(messages, ensure_ascii=False) == settled


def test_a_calculation_keeps_what_it_was_computed_by_as_long_as_its_rows():
    """Asked which definitions its figures were computed by, a turn answered that it had been
    given none: they went with the calculation's SQL and notes (2026-12-31)."""
    said = {**licenses(), "reason": "해지하지 않은 라이선스만 셉니다."}
    long = {**licenses(), "reason": "가" * (KEPT_REASON + 1)}
    asking = {"status": "needs_clarification", "reason": "어느 상태인지 정해지지 않았습니다."}
    messages = [batch(split(said, long, asking)), batch(documents(40)), batch(asking)]
    compact(messages, 1_000, keep_last=True)
    first, second = next(tool_results(messages[:1]))["part_results"]
    assert first["reason"] == said["reason"] and first["rows"] == licenses()["rows"]
    assert second["reason"] == "가" * KEPT_REASON
    compact(messages, size(messages), keep_last=False)
    assert "해지하지" not in json.dumps(messages, ensure_ascii=False)
    assert all("reason" not in result for result in tool_results(messages))
    settled = json.dumps(messages, ensure_ascii=False)
    assert compact(messages, size(messages), keep_last=False) == 0
    assert json.dumps(messages, ensure_ascii=False) == settled


def test_a_turn_holds_what_it_read_until_one_result_is_compacted():
    messages = [batch(documents(40)), batch(licenses())]
    assert whole(messages) and whole([{"role": "user", "content": [{"text": "질문"}]}])
    compact(messages, 1, keep_last=True)
    assert not whole(messages)


def test_a_turn_as_long_as_one_may_be_keeps_the_documents_it_read_for_its_answer():
    """Two responses that read definitions, one that searches, one that reads and one that
    calculates, each result as long as one may be: at the bound before, the fourth result took
    the first ones from the turn, and its answer could not say what it had read."""
    limits = AgentLimits()
    loop, turn = loop_for(Script(obeys=True), limits)
    turn.messages = [{"role": "user", "content": [{"text": "질문"}]}]
    # The tools' schemas, as long as the product's are.
    schemas = [{"toolSpec": {"name": "read", "description": "x" * 22_000}}]
    for start in range(6):
        turn.messages.append(batch(model_result(documents(200), limits.result_bytes), start=start))
    assert size(turn.messages) > 5.5 * limits.result_bytes
    assert asyncio.run(loop._within_context(turn, schemas))
    assert whole(turn.messages) and not turn.wrap_up


def test_only_a_small_and_complete_data_answer_keeps_its_rows():
    many = answered("", rows=KEPT_ROWS + 1)
    wide = {**answered("", rows=2), "rows": [["가" * KEPT_ROWS_BYTES, "1"], ["나", "2"]]}
    cut = {**answered("", rows=0), "rows": [["a", "1"]], "rows_available": 50}
    for result in (many, wide, cut):
        messages = [batch(result), batch(documents(40)), batch(documents(1))]
        compact(messages, 1_000, keep_last=True)
        kept = next(tool_results(messages[:1]))
        assert kept["compacted_by_host"] and "rows" not in kept
    within = answered("", rows=KEPT_ROWS)
    whole = {"status": "answered", "part_results": [within]}
    messages = [batch(whole), batch(documents(40)), batch(documents(1))]
    compact(messages, 1_000, keep_last=True)
    (part,) = next(tool_results(messages[:1]))["part_results"]
    assert part["rows"] == within["rows"]


def test_an_answer_composed_after_compaction_still_reads_the_rows_it_fetched():
    model = Script(obeys=True)
    # Roomy enough for the rows beside the system prompt, whatever its length, still
    # small enough that the documents are compacted.
    from application.questions.agent_loop import system

    roomy = LIMITS.model_copy(
        update={"context_bytes": 36_000 + len(json.dumps(system(), ensure_ascii=False).encode())}
    )
    loop, turn = loop_for(model, roomy, data=licenses())
    asyncio.run(loop._run(turn))
    assert turn.status == "completed" and model.told[-1]
    assert max(model.requests) <= roomy.context_bytes
    results = list(tool_results(model.last))
    assert any(r.get("compacted_by_host") for r in results)
    (data,) = [r for r in results if r.get("total_rows") == 2]
    assert data["rows"] == licenses()["rows"]


def tool_use(name, id, arguments=None):
    return {"toolUse": {"toolUseId": id, "name": name, "input": arguments or {}}}


class Script:
    """A model that explores documents after one data question, whatever it is told,
    unless `obeys` the host's request to answer from what it gathered."""

    def __init__(self, obeys=False, asks=True, always_asks=False):
        self.obeys, self.asks, self.always_asks = obeys, asks, always_asks
        self.requests, self.told, self.last = [], [], []

    async def complete(self, model_id, messages, tools, output_tokens):
        self.requests.append(size(messages))
        self.last = json.loads(json.dumps(messages))
        told = any(b.get("text") == WRAP_UP for b in messages[-1]["content"])
        self.told.append(told)
        if told and self.obeys:
            return ModelReply(content=[{"text": "정리한 답입니다."}])
        n = len(self.requests)
        asks = self.always_asks or (n == 1 and self.asks)
        name = "ask" if asks else "list_documents"
        return ModelReply(content=[tool_use(name, f"call-{n}", {"question": "q"})])


def loop_for(model, limits, data=None):
    async def nothing(*_):
        pass

    async def schemas():
        return []

    async def execute(turn, call):
        if call.name == "ask":
            return data or answered("사용 중인 프로파일은 30개입니다.")
        return documents(60, call.id)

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
        question="사용 중인 프로파일 목록",
        model_id="fake",
        created_at=now,
        deadline=now + timedelta(minutes=5),
        scope=AnsweredScope.of(EVERYTHING),
        status="running",
        limits=limits,
    )
    return loop, turn


LIMITS = AgentLimits(context_bytes=30_000, result_bytes=12_000, model_calls=12, tool_calls=20)


def test_a_turn_past_its_context_answers_from_the_data_answer_it_gathered():
    model = Script()
    loop, turn = loop_for(model, LIMITS)
    asyncio.run(loop._run(turn))
    assert turn.status == "completed", turn.error
    assert turn.text.startswith("사용 중인 프로파일은 30개입니다.")
    assert "문맥 한도" in turn.text
    # Every request sent stayed within the bound; older results were compacted for it.
    assert max(model.requests) <= LIMITS.context_bytes
    assert any(r.get("compacted_by_host") for r in tool_results(turn.messages))


def test_a_model_told_the_context_is_full_answers_in_its_own_words():
    model = Script(obeys=True)
    loop, turn = loop_for(model, LIMITS)
    asyncio.run(loop._run(turn))
    assert turn.status == "completed" and turn.text == "정리한 답입니다."
    assert turn.wrap_up


def test_compaction_keeps_a_long_exploration_going_until_its_last_response():
    model = Script()
    roomy = LIMITS.model_copy(update={"context_bytes": 60_000, "model_calls": 6})
    loop, turn = loop_for(model, roomy)
    asyncio.run(loop._run(turn))
    # Six responses of exploration fit by compaction; only the last is asked to answer.
    assert len(model.requests) == 6 and max(model.requests) <= roomy.context_bytes
    assert model.told == [False] * 5 + [True]
    # It explored instead: the call limit ends it on the data answer it gathered.
    assert turn.status == "completed", turn.error
    assert turn.text.startswith("사용 중인 프로파일은 30개입니다.") and "작업 한도" in turn.text


def test_the_last_allowed_response_is_asked_to_answer_in_its_own_words():
    model = Script(obeys=True)
    roomy = LIMITS.model_copy(update={"context_bytes": 160_000, "model_calls": 3})
    loop, turn = loop_for(model, roomy)
    asyncio.run(loop._run(turn))
    assert model.told == [False, False, True]
    assert turn.status == "completed" and turn.text == "정리한 답입니다."


@pytest.mark.parametrize(
    ("limits", "script"),
    [
        ({"tool_calls": 3}, {}),
        ({"asks": 1}, {"always_asks": True}),
    ],
)
def test_past_a_tool_or_data_question_limit_the_turn_answers_from_what_it_gathered(limits, script):
    from core.query.execution_trace import Trace, tracing

    model = Script(**script)
    roomy = LIMITS.model_copy(update={"context_bytes": 160_000, **limits})
    loop, turn = loop_for(model, roomy)
    trace = Trace({})
    with tracing(trace):
        asyncio.run(loop._run(turn))
    events = [s for s in trace.spans if s["kind"] == "agent.limit"]
    assert any(s["resource"] in limits and s["action"] == "drop_tool" for s in events)
    assert turn.status == "completed", turn.error
    assert turn.text.startswith("사용 중인 프로파일은 30개입니다.") and "작업 한도" in turn.text
    assert len(turn.calls) <= roomy.tool_calls
    assert sum(c.name == "ask" for c in turn.calls) <= roomy.asks
    # Every call in the transcript has its result: a dropped call is never left open.
    uses = {
        b["toolUse"]["toolUseId"] for m in turn.messages for b in m["content"] if "toolUse" in b
    }
    results = {
        b["toolResult"]["toolUseId"]
        for m in turn.messages
        for b in m["content"]
        if "toolResult" in b
    }
    assert uses == results


def test_with_nothing_gathered_the_call_limit_still_fails_the_turn():
    model = Script(asks=False)
    roomy = LIMITS.model_copy(update={"context_bytes": 160_000, "model_calls": 3})
    loop, turn = loop_for(model, roomy)
    asyncio.run(loop._run(turn))
    assert turn.status == "failed" and "모델 호출 한도" in turn.error and turn.text == ""


def test_a_turn_checkpointed_before_the_rename_keeps_its_wrap_up():
    _, turn = loop_for(Script(), LIMITS)
    stored = json.loads(turn.model_dump_json()) | {"context_wrap_up": True}
    assert AgentTurn.model_validate(stored).wrap_up


def test_with_nothing_gathered_the_context_limit_still_fails_the_turn():
    model = Script(asks=False)
    loop, turn = loop_for(model, LIMITS)
    asyncio.run(loop._run(turn))
    assert turn.status == "failed" and "문맥 한도" in turn.error and turn.text == ""


def test_a_clarify_over_a_shortened_list_is_grounded_and_ends_the_turn():
    """A long document list was once cut into an encoded preview, which grounds nothing:
    the agent's clarify was refused and it kept exploring past its context. Its kept
    entries now ground the options, and the clarify ends the turn."""

    class Asks:
        def __init__(self):
            self.requests = []

        async def complete(self, model_id, messages, tools, output_tokens):
            self.requests.append(size(messages))
            if len(self.requests) == 1:
                return ModelReply(content=[tool_use("list_documents", "list")])
            (shown,) = list(tool_results(messages[-1:]))
            options = [
                {"label": d["name"], "description": "자료", "ref": d["id"]}
                for d in shown["documents"][:2]
            ]
            arguments = {"kind": "choice", "term": "이 기능", "question": "어느 자료인가요?"}
            return ModelReply(
                content=[tool_use("clarify", "ask", arguments | {"options": options})]
            )

    model = Asks()
    loop, turn = loop_for(model, AgentLimits())

    async def execute(turn, call):
        if call.name == "clarify":
            asked = asked_back(call.arguments, turn.messages, [])
            if isinstance(asked, str):
                return {"tool_error": True, "message": asked}
            turn.clarification, turn.choices = asked
            return {"status": "needs_clarification", "clarification": {"question": "어느?"}}
        return documents(200, "manual")

    loop.tools.execute = execute
    asyncio.run(loop._run(turn))
    assert turn.status == "completed" and turn.clarification is not None
    assert len(model.requests) == 2 and [c.ref for c in turn.choices] == ["manual-0", "manual-1"]


COMPOSE = {"toolSpec": {"name": "compose_answer", "inputSchema": {"json": {"type": "object"}}}}


class Reader:
    """A document reader that ignores the host's request to answer: it searches again.
    `composes`: whether a response made to call compose_answer does."""

    def __init__(self, composes=True):
        self.composes, self.forced, self.told = composes, [], []

    async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
        self.forced.append(forced)
        self.told.append(any(b.get("text") == WRAP_UP for b in messages[-1]["content"]))
        n = len(self.forced)
        if forced and self.composes:
            return ModelReply(content=[tool_use("compose_answer", f"compose-{n}", {"s": 1})])
        return ModelReply(content=[tool_use("search_documents", f"call-{n}", {"query": "q"})])


def reader_loop(model, limits, *, found=True):
    loop, turn = loop_for(model, limits)

    async def schemas():
        return [COMPOSE]

    async def execute(turn, call):
        if call.name == "compose_answer":
            return {"status": "grounded_answer", "sections": [], "message": "자료로 정리한 답."}
        if not found:
            return {"tool_error": True, "message": "검색하지 못했습니다."}
        id = f"guide-{call.id}"
        turn.source_revisions[id] = {"analysis_version": 1}
        return {"status": "completed", "matches": [{"document_id": id, "document_name": "안내서"}]}

    loop.tools = SimpleNamespace(schemas=schemas, execute=execute)
    return loop, turn


READER = AgentLimits(context_bytes=160_000, model_calls=8, tool_calls=4)


def test_a_reader_that_ignores_the_request_to_answer_is_made_to_compose_once():
    model = Reader()
    loop, turn = reader_loop(model, READER)
    asyncio.run(loop._run(turn))
    assert turn.status == "completed", turn.error
    assert turn.text == "자료로 정리한 답." and turn.final_compose == "sent"
    # Asked once, as the last response, after it ignored the request to answer.
    assert model.forced[:-1] == [None] * (len(model.forced) - 1)
    assert model.forced[-1] == "compose_answer" and model.told[-2]
    # The ignored call never entered the transcript; every call there has its result.
    uses = {
        b["toolUse"]["toolUseId"] for m in turn.messages for b in m["content"] if "toolUse" in b
    }
    results = {
        b["toolResult"]["toolUseId"]
        for m in turn.messages
        for b in m["content"]
        if "toolResult" in b
    }
    assert uses == results and len(turn.calls) <= READER.tool_calls


def test_the_last_model_call_is_kept_for_the_final_compose():
    model = Reader()
    loop, turn = reader_loop(model, READER.model_copy(update={"model_calls": 3, "tool_calls": 12}))
    asyncio.run(loop._run(turn))
    assert model.forced == [None, None, "compose_answer"] and model.told == [False, True, True]
    assert turn.status == "completed" and turn.text == "자료로 정리한 답."


def test_a_compose_refused_again_names_the_documents_it_read():
    model = Reader(composes=False)
    loop, turn = reader_loop(model, READER)
    asyncio.run(loop._run(turn))
    assert turn.status == "completed", turn.error
    assert "확인한 자료" in turn.text and "- 안내서" in turn.text and "작업 한도" in turn.text
    assert model.forced.count("compose_answer") == 1


def test_a_turn_that_read_nothing_still_fails_on_its_limit():
    model = Reader()
    loop, turn = reader_loop(model, READER, found=False)
    asyncio.run(loop._run(turn))
    assert turn.status == "failed" and "도구 호출 한도" in turn.error
    assert "compose_answer" not in model.forced


def test_the_agent_span_says_how_the_turn_ended():
    traces = []
    model = Reader()
    loop, turn = reader_loop(model, READER, found=False)
    loop.record_trace = traces.append
    asyncio.run(loop.run(turn))
    (agent,) = [s for s in traces[0].spans if s["kind"] == "agent"]
    assert agent["turn_status"] == "failed" and "도구 호출 한도" in agent["turn_error"]
    assert agent["tool_calls"] == len(turn.calls) and agent["tools"][0] == "search_documents"


class CutDrafter:
    """A reader whose second response is cut at the output cap (a long drafted answer);
    `cut_again`: the forced compose is cut too."""

    def __init__(self, cut_again=False):
        self.cut_again, self.forced, self.caps = cut_again, [], []

    async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
        self.forced.append(forced)
        self.caps.append(output_tokens)
        n = len(self.forced)
        if forced:
            if self.cut_again:
                return ModelReply(content=[{"text": "…"}], stop="max_tokens")
            return ModelReply(content=[tool_use("compose_answer", f"compose-{n}", {"s": 1})])
        if n == 1:
            return ModelReply(content=[tool_use("search_documents", f"call-{n}", {"query": "q"})])
        return ModelReply(content=[{"text": "긴 답" * 900}], stop="max_tokens")


def test_a_response_cut_at_the_output_cap_is_composed_once_with_a_larger_cap():
    """A call that hit the 2,048-token cap failed the turn. Instead, one
    last compose_answer, with FORCED_COMPOSE_TOKENS, from what the turn read."""
    from application.questions.agent_loop import FORCED_COMPOSE_TOKENS

    model = CutDrafter()
    loop, turn = reader_loop(model, READER)
    asyncio.run(loop._run(turn))
    assert turn.status == "completed", turn.error
    assert turn.text == "자료로 정리한 답." and turn.final_compose == "sent"
    assert model.forced == [None, None, "compose_answer"]
    # Source responses already receive the composition budget; even a provider cut
    # still gets only one final retry.
    assert model.caps == [READER.output_tokens, FORCED_COMPOSE_TOKENS, FORCED_COMPOSE_TOKENS]
    # The cut response never entered the transcript.
    assert not any("긴 답" in str(b.get("text", "")) for m in turn.messages for b in m["content"])


def test_a_compose_cut_again_fails_the_turn():
    model = CutDrafter(cut_again=True)
    loop, turn = reader_loop(model, READER)
    asyncio.run(loop._run(turn))
    assert turn.status == "failed" and "응답 길이 한도" in (turn.error or "")
    assert model.forced == [None, None, "compose_answer"]
