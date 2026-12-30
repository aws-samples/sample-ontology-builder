"""The complete target list is offered before any child query can execute."""

from collections import Counter
from threading import Barrier, Lock

import pytest

from application.questions.agent_loop import ModelReply
from application.questions.agent_models import AgentLimits
from core.analysis.athena import QueryResult
from core.query.answer import MOST_PARTS
from packages.apps.answerer.tests.test_agent import Model, create, run
from packages.apps.answerer.tests.test_answerer import COUNTED


@pytest.fixture
def enabled(app):
    app.state.agent_chat = True
    app.state.agent_service.limits = AgentLimits(admission_wait_seconds=2)
    return app.state.agent_service


@pytest.mark.parametrize("chosen", [[3, 1, 0, 2], [3, 1]])
def test_agent_waits_at_the_scope_gate_then_runs_only_explicitly_selected_queries(
    app, client, as_user, connected, enabled, model, source_queries, monkeypatch, chosen
):
    # Up to MOST_PARTS are run without asking (answer._split); more are offered.
    offered = [f"저장된 조회 {index + 1}의 결제 건수" for index in range(MOST_PARTS + 1)]
    original = "I am userId-4821. Compare the records for every requested service."
    planning_question = "요청한 전체 서비스의 기록을 각각 확인해 주세요."
    runner = app.state.question_runner
    runner.split_questions = True
    runner.parts_together = True
    model.spec = {"answerable": False, "reason": "서로 다른 조회", "parts": offered}
    source_queries.sql.clear()
    source_queries.result = QueryResult(["count"], [["7"]], 0, types=("bigint",))
    calls = []
    lock, barrier = Lock(), Barrier(2, timeout=5)
    active = peak = 0
    asks = runner.ask

    def observed(project_id, text, snapshot, *args, **kwargs):
        nonlocal active, peak
        with lock:
            calls.append(text)
        if text not in offered:
            return asks(project_id, text, snapshot, *args, **kwargs)
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            barrier.wait()
            return asks(project_id, text, snapshot, *args, **kwargs)
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(runner, "ask", observed)
    initial_model = Model(
        ModelReply(
            [
                {
                    "toolUse": {
                        "toolUseId": "plan-targets",
                        "name": "ask",
                        "input": {
                            "question": planning_question,
                            "commentary": "요청하신 서비스별 조회 범위를 먼저 확인하겠습니다.",
                        },
                    }
                },
                {
                    "toolUse": {
                        "toolUseId": "must-not-bypass-gate",
                        "name": "ask",
                        "input": {"question": "선택 전에 다른 서비스를 실행하지 마세요."},
                    }
                },
            ]
        )
    )
    receipt = create(client, as_user, connected, question=original)
    first_events = run(app, initial_model, connected, receipt["turn"]["id"])
    first = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert first.status == "completed"
    assert len(initial_model.requests) == 1
    assert calls == [planning_question]
    assert source_queries.sql == []
    assert first_events[-1]["type"] == "done"
    # The queued second tool call was never dispatched after the first exposed a gate.
    planning_call = next(call for call in first.calls if call.id == "plan-targets")
    bypass_call = next(call for call in first.calls if call.id == "must-not-bypass-gate")
    assert app.state.questions.get(connected, bypass_call.question_id) is None
    gate = app.state.questions.get(connected, planning_call.question_id)
    assert gate.status == "needs_clarification" and gate.parts == []
    # Nor is it named to a reader of the turn, who would wait for a result of it.
    assert first.result_ids() == [gate.id] == first_events[-2]["question"]["parts"]
    selection = gate.answer.scope_selection
    assert selection is not None
    assert [part.question for part in selection.parts] == offered
    questions = app.state.questions.in_conversation(connected, first.conversation_id)
    assert all(not question.parent_id for question in questions)
    assert enabled.turns.active("alice") is None
    # Reconnecting to the pending target list must not itself submit any selection.
    run(app, initial_model, connected, first.id)
    assert calls == [planning_question] and source_queries.sql == []

    model.spec = COUNTED
    body = {
        "question": original,
        "conversation_id": first.conversation_id,
        "reply_to": gate.id,
        "reply": {"scope_selection_id": selection.id, "selected_parts": chosen},
    }
    second = create(client, as_user, connected, nonce="explicit-scope-gate-reply", **body)
    # The outer planner must not re-expand the original all-services request after a
    # subset was approved. Results come only from the saved selected query jobs.
    forbidden_planner = Model(
        ModelReply(
            [
                {
                    "toolUse": {
                        "toolUseId": "broaden-again",
                        "name": "ask",
                        "input": {"question": original},
                    }
                }
            ]
        )
    )
    final_events = run(app, forbidden_planner, connected, second["turn"]["id"])
    current = enabled.get(connected, second["turn"]["id"], "alice")
    assert current.status == "completed" and current.completion_ready and current.reply_applied
    assert current.model_calls == 0 and forbidden_planner.requests == []
    assert [call.name for call in current.calls] == ["reply"]
    accepted = app.state.questions.get(connected, current.calls[0].question_id)
    assert accepted.status == "split"
    assert accepted.term_answer.selected_parts == sorted(chosen)
    children = [app.state.questions.get(connected, child_id) for child_id in accepted.parts]
    expected = [offered[index] for index in sorted(chosen)]
    assert [child.question for child in children] == expected
    assert Counter(calls) == Counter([planning_question, *expected])
    assert len(source_queries.sql) == len(chosen)
    assert peak == 2 and active == 0
    assert all(child.status == "answered" and child.answer.rows == [["7"]] for child in children)
    assert all(child.asked_as == "userId-4821" for child in children)
    assert all(child.question in child.person_words for child in children)
    assert all(child.reference_day == gate.reference_day for child in children)
    assert accepted.knowledge_added is None and accepted.applied_answer is None
    assert {child.id for child in children} <= set(final_events[-2]["question"]["parts"])
    repeated = create(client, as_user, connected, nonce="explicit-scope-gate-reply", **body)
    assert repeated["turn"]["id"] == current.id
    run(app, forbidden_planner, connected, current.id)
    assert len(source_queries.sql) == len(chosen) and forbidden_planner.requests == []
