"""What a person is told while an agent turn works (agent_steps): one current step in fixed
words, labels only, and data results shown early only once nothing left can change them."""

import asyncio
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_agent_context import answered, loop_for, tool_use

from application.questions.agent_loop import ModelReply
from application.questions.agent_models import (
    AgentLimits,
    AgentTurn,
    NarrationView,
    StepCode,
    ToolCall,
    view,
)
from application.questions.agent_steps import (
    NARRATION,
    TEMPLATES,
    close,
    first_result_ms,
    follow,
    labels,
    narrate_agent,
    narrate_data,
    narrate_plan,
    narration_text,
    note_ready,
    progress_event,
    settled,
    step_to,
    text,
    total_ms,
)
from application.questions.agent_words import untrusted
from application.questions.question_store import PlannedCalculation, PlannedMeasure

CODES: tuple[StepCode, ...] = tuple(TEMPLATES)
WORDS = {
    "metric": "결제 건수",
    "table": "결제 기록",
    "document": "안내서.pdf",
    "done": 1,
    "total": 3,
}


def a_turn():
    _, turn = loop_for(None, AgentLimits())
    return turn


@pytest.mark.parametrize("code", CODES)
def test_every_step_has_a_sentence_in_each_language_with_and_without_its_words(code):
    from application.questions.agent_models import TurnStep

    now = datetime.now(UTC)
    bare = TurnStep(sequence=1, step=code, started_at=now)
    full = TurnStep(sequence=1, step=code, words=WORDS, started_at=now)
    said = {language: text(bare, language) for language in ("ko", "en", "ja")}
    assert all(said.values()) and len(set(said.values())) == 3
    for language in ("ko", "en", "ja"):
        filled = text(full, language)
        assert "{" not in filled and "}" not in filled
    # A language with no sentences of its own is told in Korean.
    assert text(bare, None) == said["ko"] == text(bare, "fr")


def test_a_sentence_fills_only_the_words_it_was_given():
    turn = a_turn()
    step_to(turn, "checking_definition", "c1", {"metric": "결제 건수"})
    assert text(turn.steps[-1], "ko") == "'결제 건수' 정의를 확인하고 있습니다"
    assert text(turn.steps[-1], "en") == "Checking the definition of '결제 건수'"
    assert text(turn.steps[-1], "ja") == "「결제 건수」の定義を確認しています"
    step_to(turn, "reading_data", "c2", {"done": 1})  # no total: the plain sentence
    assert text(turn.steps[-1], "ko") == "데이터를 조회하고 있습니다"
    step_to(turn, "reading_data", "c2", {"total": 3})
    assert text(turn.steps[-1], "en") == "Reading data (1 of 3 parts done)"


def test_one_current_step_replaces_the_last_and_keeps_its_history():
    turn = a_turn()
    assert step_to(turn, "understanding")
    assert not step_to(turn, "understanding")  # the same step is not said again
    assert step_to(turn, "reading_data", "ask-1")
    assert step_to(turn, "reading_data", "ask-1", {"done": 0, "total": 2})
    assert len(turn.steps) == 2 and turn.steps[-1].words == {"done": 0, "total": 2}
    assert turn.steps[0].finished_at is not None and turn.steps[-1].finished_at is None
    event = progress_event(turn)
    assert event is not None and event["step"] == "reading_data" and not event["finished"]
    assert [s["step"] for s in event["history"]] == ["understanding", "reading_data"]
    turn.status, turn.text = "completed", "답"
    turn.finished_at = datetime.now(UTC)
    close(turn, turn.finished_at)
    event = progress_event(turn)
    assert event is not None and event["finished"]
    assert all(s["finished_at"] for s in event["history"])
    assert event["first_result_ms"] == event["total_ms"] == total_ms(turn)


def test_the_repair_is_said_until_its_tools_run():
    turn = a_turn()
    step_to(turn, "coverage_repair")
    follow(turn, "review")
    follow(turn, "understand")
    assert turn.steps[-1].step == "coverage_repair"
    turn.calls.append(ToolCall(id="ask-2", name="ask", arguments={}))
    follow(turn, "query", "ask-2")
    assert turn.steps[-1].step == "reading_data"


def test_a_step_names_labels_the_turn_read_never_ids():
    turn = a_turn()
    listed = {
        "metrics": [
            {"id": "metric_1", "label": "결제 건수", "definition_tool": "get_metric",
             "table": "table_1", "table_label": "결제 기록"},
            {"id": "metric_2", "label": "metric_2", "definition_tool": "get_metric"},
            {"id": "metric_3", "label": "game_dw.user_mst", "definition_tool": "get_metric"},
            {"id": "metric_4", "label": "긴\n이름 " + "가" * 200, "definition_tool": "get_metric"},
        ],
        "documents": [{"id": "doc-1", "name": "라이선스 안내서.pdf", "media_type": "text/plain"}],
    }  # fmt: skip
    turn.messages.append(
        {"role": "user", "content": [{"toolResult": {"content": [{"text": untrusted(listed)}]}}]}
    )
    found = labels(turn)
    assert found["metric"]["metric_1"] == "결제 건수"
    assert "metric_2" not in found["metric"] and "metric_3" not in found["metric"]
    assert "\n" not in found["metric"]["metric_4"] and len(found["metric"]["metric_4"]) == 80
    assert found["table"] == {"table_1": "결제 기록"}
    assert found["document"] == {"doc-1": "라이선스 안내서.pdf"}
    for id, name, key, word in [
        ("c1", "get_metric", "metric_id", ("metric", "결제 건수")),
        ("c2", "describe_knowledge", "table", ("table", "결제 기록")),
        ("c3", "get_document_evidence", "document_id", ("document", "라이선스 안내서.pdf")),
        ("c4", "get_metric", "metric_id", None),
    ]:
        target = {"c1": "metric_1", "c2": "table_1", "c3": "doc-1", "c4": "metric_2"}[id]
        turn.calls.append(ToolCall(id=id, name=name, arguments={key: target}))
        follow(turn, "documents" if name.startswith("get_document") else "knowledge", id)
        assert turn.steps[-1].words == (dict([word]) if word else {})


@pytest.mark.parametrize(
    "result",
    [
        {"status": "needs_clarification", "question_id": "q", "clarification": {"question": "?"}},
        {"status": "running", "question_id": "q"},
        {"status": "failed", "question_id": "q"},
        {"status": "split", "question_id": "q", "parts": ["a", "b"]},
        {"status": "answered", "question_id": "q", "withheld": "access.narrowed"},
        # Owed to the coverage review: it may ask again, or ask the person the service.
        {"status": "answered", "question_id": "q", "services_not_read": ["베타"]},
        {"status": "answered", "question_id": "q", "figures_not_computed": ["매출"]},
        {"status": "not_answerable", "question_id": "q", "planned_figures": ["a", "b"]},
        {"status": "answered"},
    ],
)
def test_a_result_that_could_still_change_is_not_settled(result):
    assert not settled(result)
    turn = a_turn()
    assert not note_ready(turn, "ask-1", result) and turn.ready == []
    assert turn.first_result_at is None


def test_a_splits_settled_parts_are_noted_once_each_in_their_place():
    turn = a_turn()
    asking = {"status": "needs_clarification", "question_id": "b", "clarification": {"q": 1}}
    split = {
        "status": "split",
        "part_results": [
            {"status": "running", "question_id": "a"},
            asking,
            {"status": "answered", "question_id": "c"},
        ],
    }
    assert note_ready(turn, "ask-1", split)
    first = turn.first_result_at
    assert [(p.part_id, p.index, p.of) for p in turn.ready] == [("c", 2, 3)]
    split["part_results"][0] = {"status": "answered", "question_id": "a"}
    assert note_ready(turn, "ask-1", split)
    assert not note_ready(turn, "ask-1", split)
    assert [p.part_id for p in turn.ready] == ["c", "a"]
    assert turn.first_result_at == first  # the first result is the first ready one


class Repairing:
    """Asks once (a result owed to the coverage review: one service of several read), then
    composes; told what is missing, asks the missing service and answers."""

    def __init__(self):
        self.calls = 0

    async def complete(self, model_id, messages, tools, output_tokens):
        self.calls += 1
        if self.calls == 1:
            return ModelReply(content=[tool_use("ask", "ask-1", {"question": "q"})])
        if self.calls == 3:
            return ModelReply(content=[tool_use("ask", "ask-2", {"question": "q2"})])
        return ModelReply(content=[{"text": f"답 {self.calls}"}])


def test_a_result_the_coverage_review_may_redo_is_never_shown_early():
    model = Repairing()
    loop, turn = loop_for(model, AgentLimits())
    owed = answered("알파 서비스의 결제는 3건입니다.", rows=1) | {"services_not_read": ["베타"]}
    clean = answered("베타 서비스의 결제는 2건입니다.", rows=1) | {"question_id": "question-2"}
    results = iter([owed, clean])

    async def execute(turn, call):
        return next(results)

    reviews = iter(
        [
            {
                "state": "partial",
                "requirements": [{"requested": "베타 서비스", "status": "missing"}],
            },
            {"state": "complete", "requirements": []},
        ]
    )

    async def review(turn):
        return next(reviews)

    loop.tools.execute = execute
    loop.review_coverage = review
    asyncio.run(loop._run(turn))
    assert turn.status == "completed", turn.error
    assert [p.part_id for p in turn.ready] == ["question-2"]
    codes = [s.step for s in turn.steps]
    assert "coverage_repair" in codes
    assert codes.index("coverage_repair") < max(
        i for i, code in enumerate(codes) if code == "reading_data"
    )
    assert turn.first_result_at == turn.ready[0].ready_at
    assert 0 <= (first_result_ms(turn) or 0) <= (total_ms(turn) or 0)


def test_the_turn_records_its_first_result_and_total_on_its_span(capsys):
    import json

    from core.query.execution_trace import Trace

    traces: list[Trace] = []
    loop, turn = loop_for(Repairing(), AgentLimits())  # one clean data question, answered
    loop.record_trace = traces.append

    async def execute(turn, call):
        return answered("결제는 3건입니다.", rows=1)

    loop.tools.execute = execute
    turn.created_at = datetime.now(UTC) - timedelta(seconds=1)
    asyncio.run(loop.run(turn))
    (span,) = [s for s in traces[0].spans if s["kind"] == "agent"]
    assert span["first_result_ms"] == first_result_ms(turn) and span["first_result_ms"] >= 1000
    assert span["total_ms"] == total_ms(turn) >= span["first_result_ms"]
    assert span["results_early"] == 1
    budget = span["budget"]
    assert budget["configured"] == turn.limits.model_dump()
    assert budget["used"]["model_calls"] == turn.model_calls
    assert budget["used"]["data_calls"] == 1
    assert budget["used"]["output_tokens_total"] == turn.output_tokens
    assert turn.response_timing_reported
    metrics = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("{") and '"ResponseSamples"' in line
    ]
    assert len(metrics) == 1
    assert metrics[0]["ResponseFirstResultMs"] == first_result_ms(turn)
    assert metrics[0]["ResponseTotalMs"] == total_ms(turn)


@pytest.mark.parametrize("checkpoint_lost", [False, True])
def test_terminal_metrics_are_not_repeated_or_emitted_without_ownership(checkpoint_lost, capsys):
    from application.questions.agent_store import TurnChanged

    loop, turn = loop_for(Repairing(), AgentLimits())
    turn.response_timing_reported = not checkpoint_lost

    async def checkpoint(current):
        if checkpoint_lost and current.finished_at is not None:
            raise TurnChanged()

    loop.checkpoint = checkpoint
    asyncio.run(loop._run(turn))
    assert '"ResponseSamples"' not in capsys.readouterr().out


def test_taking_back_a_preface_keeps_every_number_already_given():
    from application.questions.agent_steps import unsay_compose

    turn = a_turn()
    step_to(turn, "understanding")
    step_to(turn, "composing")
    sent = turn.steps[-1].sequence
    unsay_compose(turn)
    assert turn.steps[-1].sequence >= sent and turn.steps[-1].step == "understanding"
    assert turn.steps[-1].finished_at is None
    step_to(turn, "checking_definition", "c1")
    assert turn.steps[-1].sequence > sent
    numbers = [s.sequence for s in turn.steps]
    assert numbers == sorted(set(numbers))


def test_a_steps_words_naming_an_unreadable_document_are_left_out():
    turn = a_turn()
    turn.calls += [
        ToolCall(id="a", name="get_document_evidence", arguments={"document_id": "doc-a"}),
        ToolCall(id="b", name="get_document_knowledge", arguments={"document_id": "doc-b"}),
    ]
    step_to(turn, "reading_documents", "a", {"document": "공개.pdf"})
    step_to(turn, "reading_documents", "b", {"document": "비공개.pdf"})
    from application.questions.agent_steps import step_documents

    assert step_documents(turn) == {"doc-a", "doc-b"}
    event = progress_event(turn, readable_documents={"doc-a"})
    assert event is not None
    assert [s["words"] for s in event["history"]] == [{"document": "공개.pdf"}, {}]
    assert event["words"] == {} and "비공개" not in str(event)

    assert view(turn, readable_documents={"doc-a"}).progress_detail is None
    turn.status = "completed"
    turn.finished_at = datetime.now(UTC)
    close(turn, turn.finished_at)
    restored = view(turn, readable_documents={"doc-a"}).progress_detail
    assert restored == progress_event(turn, now=turn.finished_at, readable_documents={"doc-a"})
    assert restored["finished"]
    assert len(restored["history"]) == 2
    assert all(step["finished_at"] for step in restored["history"])
    assert "비공개" not in str(restored)
    assert "공개.pdf" not in str(view(turn).progress_detail)
    assert view(turn, withheld="access.narrowed").progress_detail is None


def listed_calls(turn: AgentTurn) -> None:
    """The turn's tool results listed one metric, with its label and its table's."""
    turn.messages = [
        {
            "role": "user",
            "content": [
                {
                    "toolResult": {
                        "toolUseId": "call-1",
                        "content": [
                            {
                                "text": untrusted(
                                    {
                                        "metrics": [
                                            {
                                                "id": "db.calls.call_count",
                                                "label": "총 통화 수",
                                                "table": "db.calls",
                                                "table_label": "교대조 실적",
                                                "definition_tool": "get_metric",
                                            }
                                        ]
                                    }
                                )
                            }
                        ],
                    }
                }
            ],
        }
    ]


def test_a_data_result_is_narrated_once_from_what_it_decided_in_each_language():
    turn = a_turn()
    listed_calls(turn)
    result = {
        "question_id": "q-1",
        "status": "answered",
        "columns": ["총 통화 수"],
        "rows_available": 1,
        "total_rows": 1,
        "period": None,
        "notes": [
            {"code": "period.whole", "params": {}},
            {"code": "scope.default_filter", "params": {"term": "정상 통화"}},
        ],
    }
    assert narrate_data(turn, result, {"q-1": ["db.calls.call_count"]})
    assert not narrate_data(turn, result, {"q-1": ["db.calls.call_count"]})  # once a part
    assert [line.kind for line in turn.narration] == ["metric", "period", "default_filter", "rows"]
    said = [narration_text(line, "ko") for line in turn.narration]
    assert said[0] == "'총 통화 수'을(를) '교대조 실적'의 수치로 계산했습니다"
    assert said[1] == "기간이 없어 전체 기간으로 계산했습니다"
    assert "db.calls" not in " ".join(said)
    for language in ("en", "ja"):
        assert all("{" not in narration_text(line, language) for line in turn.narration)
    assert set(NARRATION) >= {line.kind for line in turn.narration}
    # Asked back or withheld: nothing said.
    asked = {**result, "question_id": "q-2", "status": "needs_clarification"}
    assert not narrate_data(turn, asked) and not narrate_data(
        turn, {**result, "question_id": "q-3", "withheld": "access.narrowed"}
    )


def test_the_agents_preface_is_kept_unless_it_says_an_internal_name():
    turn = a_turn()
    use = {"toolUse": {"toolUseId": "c", "name": "ask", "input": {}}}
    assert narrate_agent(turn, [{"text": "기간이 없어\n전체 기간으로 계산하겠습니다."}, use])
    assert turn.narration[-1].text == "기간이 없어 전체 기간으로 계산하겠습니다."
    assert not narrate_agent(turn, [{"text": "sales_txn_rows를 보겠습니다."}, use])
    assert not narrate_agent(turn, [{"text": "답입니다."}])  # an answer, not a preface
    assert len(turn.narration) == 1


def test_a_plan_is_a_current_view_and_never_a_persistent_claim_about_the_answer():
    turn = a_turn()
    listed_calls(turn)
    running = {
        "question_id": "q-1",
        "status": "running",
        "step": "query",
        "planned": PlannedCalculation(
            measures=[PlannedMeasure(metric="db.calls.call_count", label="call_count")],
            whole=True,
            default_filters=["우리 회사"],
        ).model_dump(mode="json"),
    }
    assert narrate_plan(turn, running)
    assert not narrate_plan(turn, running)  # once a part
    assert not narrate_plan(turn, {**running, "question_id": "q-2", "withheld": "access.narrowed"})
    assert not turn.narration
    [plan] = view(turn).current_plans
    assert plan.question_id == "q-1"
    assert plan.measures == ["총 통화 수"]
    assert plan.filters == ["우리 회사"]
    assert plan.period == "기간이 없어 전체 기간으로 계산하겠습니다"
    assert view(turn, withheld="access.narrowed").current_plans == []
    returned = {
        "question_id": "q-1",
        "status": "answered",
        "columns": ["총 통화 수"],
        "rows_available": 1,
        "total_rows": 1,
        "notes": [{"code": "period.whole", "params": {}}],
    }
    assert narrate_data(turn, returned, {"q-1": ["db.calls.call_count"]})
    assert not turn.current_plans
    assert [line.kind for line in turn.narration] == ["metric", "period", "rows"]
    assert narration_text(turn.narration[-1], "ko") == "수치를 받았습니다"
    assert view(turn, withheld="access.narrowed").narration == []


def test_a_reopened_turn_says_when_each_line_was_said():
    """The turn API keeps each narration line's server time, the clock its steps'
    `started_at` use, so the screen places the line under its step after a reload."""
    turn = a_turn()
    use = {"toolUse": {"toolUseId": "c", "name": "ask", "input": {}}}
    said = datetime(2026, 11, 19, 0, 0, 2, tzinfo=UTC)
    assert narrate_agent(turn, [{"text": "총 통화 수를 보겠습니다."}, use], said)
    [line] = view(turn).narration
    assert line.at == said
    assert line.model_dump(mode="json")["at"] == "2026-11-19T00:00:02Z"
    # A line stored before views carried a time still reads, without one.
    assert NarrationView(sequence=1, source="agent", text="옛 줄").at is None


@pytest.mark.parametrize(
    "change",
    [
        {"step": "retry"},
        {"step": "search"},
        {"step": "data_clock"},
        {"stage": "direct"},
        {"stage": "ontop"},
        {"status": "needs_clarification"},
        {"status": "failed"},
        {"status": "answered"},
        {"cancel_requested": True},
        {"withheld": "access.narrowed"},
        {"planned": None},
    ],
)
def test_current_plan_is_removed_by_a_new_attempt_path_or_terminal_read(change):
    turn = a_turn()
    running = {
        "question_id": "q-1",
        "status": "running",
        "stage": "queryspec",
        "step": "query",
        "planned": {
            "revision": 5,
            "attempt": 1,
            "measures": [{"label": "운행 수"}],
            "groups": ["출발 주"],
            "relationships": ["출발 공항"],
        },
    }
    assert narrate_plan(turn, running)
    [first] = turn.current_plans
    assert (first.revision, first.attempt, first.groups, first.relationships) == (
        5,
        1,
        ["출발 주"],
        ["출발 공항"],
    )
    assert narrate_plan(turn, {**running, **change})
    assert not turn.current_plans
    assert not turn.narration


def test_a_new_plan_replaces_the_previous_generation_without_losing_sibling_plans():
    turn = a_turn()
    first = {
        "question_id": "q-1",
        "status": "running",
        "step": "query",
        "planned": {"revision": 5, "attempt": 1, "measures": [{"label": "운행 수"}]},
    }
    assert narrate_plan(turn, first)
    assert narrate_plan(turn, {**first, "question_id": "q-2"})
    changed = {
        **first,
        "planned": {"revision": 9, "attempt": 2, "measures": [{"label": "승객 수"}]},
    }
    assert narrate_plan(turn, changed)
    assert [(p.question_id, p.revision, p.measures) for p in turn.current_plans] == [
        ("q-1", 9, ["승객 수"]),
        ("q-2", 5, ["운행 수"]),
    ]
    turn.cancel_requested = True
    assert view(turn).current_plans == []
    turn.cancel_requested = False
    turn.status = "completed"
    assert view(turn).current_plans == []


@pytest.mark.parametrize(
    ("step", "expected"),
    [
        ("prepare", "preparing_knowledge"),
        ("search", "searching_schema"),
        ("interpret", "interpreting_question"),
        ("retry", "interpreting_question"),
        ("data_clock", "checking_data_dates"),
        ("query", "running_query"),
        ("review", "verifying_result"),
        ("evidence", "finding_evidence"),
    ],
)
def test_observed_question_steps_are_not_collapsed_into_reading_data(step, expected):
    turn = a_turn()
    turn.calls = [ToolCall(id="ask", name="ask", arguments={}, status="running")]
    assert turn.advance("query", "ask", stage="queryspec", step=step)
    assert turn.steps[-1].step == expected
    assert not turn.advance("query", "ask", stage="queryspec", step=step)


def test_an_answer_a_later_path_computed_is_never_said_as_the_failed_specs_plan():
    """The direct path summed one table while the QuerySpec that fell
    through measured another; its metric was said as the one computed. The plan's lines go,
    no metric is said, the rows are."""
    turn = a_turn()
    listed_calls(turn)
    running = {
        "question_id": "q-1",
        "status": "running",
        "planned": PlannedCalculation(
            measures=[PlannedMeasure(metric="db.calls.call_count", label="call_count")],
            whole=True,
        ).model_dump(mode="json"),
    }
    assert narrate_plan(turn, running)
    returned = {
        "question_id": "q-1",
        "status": "answered",
        "engine": "direct",
        "columns": ["total"],
        "rows_available": 1,
        "total_rows": 1,
        "notes": [{"code": "scope.default_filter", "params": {"term": "우리 회사"}}],
    }
    assert narrate_data(turn, returned, {"q-1": ["db.calls.call_count"]})
    assert [line.kind for line in turn.narration] == ["default_filter", "rows"]
    # Narrated from its stored question: the spec it keeps is not read.
    from application.questions.question_store import InMemoryQuestionRepository, Question
    from core.query.answer import Answer
    from core.query.spec import Measure, QuerySpec

    spec = QuerySpec(answerable=True, measures=[Measure(metric="db.calls.call_count", label="n")])
    questions = InMemoryQuestionRepository()
    for engine in ("direct", "queryspec"):
        questions.put(
            Question(
                id=f"q-{engine}",
                project_id="p",
                conversation_id="c",
                question="통화 수",
                asked_by="owner",
                asked_at=datetime.now(UTC),
                status="answered",
                answer=Answer(
                    question="통화 수", knowledge_version=1, status="answered", engine=engine,
                    spec=spec,
                    columns=["n"], rows=[["7"]],
                ),
            )
        )  # fmt: skip
        loop, fresh = loop_for(None, AgentLimits())
        listed_calls(fresh)
        loop.service = type("S", (), {"questions": questions})()
        result = {**returned, "question_id": f"q-{engine}", "engine": engine, "notes": []}
        asyncio.run(loop._narrate(fresh, result))
        kinds = [line.kind for line in fresh.narration]
        assert kinds == (["rows"] if engine == "direct" else ["metric", "rows"])


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_path_steps_use_fixed_words_and_keep_old_step_codes(language):
    turn = a_turn()
    turn.response_language = language
    turn.calls = [ToolCall(id="ask", name="ask", arguments={}, status="running")]
    for path in [
        "ontop_write",
        "ontop_translate",
        "ontop_run",
        "direct_write",
        "direct_explore:0:2",
        "direct_write:2",
        "direct_check:2",
        "direct_run:2",
    ]:
        stage = path.split("_")[0]
        assert turn.advance("query", "ask", stage=stage, step=path)
        assert not turn.advance("query", "ask", stage=stage, step=path)
    turn.advance("review", "ask", stage="direct", step="review")
    assert [step.step for step in turn.steps] == [
        "interpreting_question",
        "interpreting_question",
        "running_query",
        "interpreting_question",
        "running_query",
        "interpreting_question",
        "verifying_result",
        "running_query",
        "verifying_result",
    ]
    restored = AgentTurn.model_validate_json(turn.model_dump_json())
    history = progress_event(restored)["history"]
    assert all(step["finished_at"] for step in history[:-1]) and not history[-1]["finished_at"]
    assert len({step["text"] for step in history}) == 8
    assert history[4]["words"] == {"activity": "direct_explore", "running": 2, "reads": 0}
    assert history[7]["words"] == {"activity": "direct_run", "reads": 2}
    assert history[-1]["words"] == {}


@pytest.mark.parametrize(
    ("stage", "activity"),
    [
        ("queryspec", "direct_run"),
        ("direct", "ontop_write"),
        ("direct", "direct_write:0:1"),
        ("direct", "direct_explore:1:0"),
        ("direct", "direct_explore:1:2:secret"),
        ("direct", "direct_write:secret"),
        ("direct", "direct_write:99999999999"),
        ("direct", "direct_write:-1"),
        ("direct", "direct_explore"),
        ("ontop", "ontop_translate:1"),
    ],
)
def test_no_raw_progress_word_or_count_from_an_unknown_operation(stage, activity):
    turn = a_turn()
    turn.calls = [ToolCall(id="ask", name="ask", arguments={}, status="running")]
    turn.advance("query", "ask", stage=stage, step=activity)
    result = progress_event(turn)
    assert result["step"] == "reading_data"
    assert not result["words"]
    assert activity not in str(result)
