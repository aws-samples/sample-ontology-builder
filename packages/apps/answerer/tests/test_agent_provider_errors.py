"""A provider outage is clearly reported while normal withdrawal and resume rules hold."""

import pytest

from application.questions.agent_errors import ModelUnavailable, ModelUsage
from application.questions.agent_loop import ModelReply
from application.questions.agent_models import AgentLimits
from packages.apps.answerer.tests.test_agent import Model, create, run


@pytest.fixture
def enabled(app):
    app.state.agent_chat = True
    app.state.agent_service.limits = AgentLimits(admission_wait_seconds=1)
    return app.state.agent_service


class Timeout(Model):
    def __init__(self, partial=False):
        super().__init__()
        self.partial = partial
        self.calls = 0

    async def stream(self, model_id, messages, tools, output_tokens, on_text):
        self.calls += 1
        if self.partial:
            await on_text("unfinished response")
        raise ModelUnavailable("timeout")


class Recoverable(Model):
    def __init__(self, *, always_fail=False, partial=False):
        super().__init__()
        self.calls = 0
        self.always_fail = always_fail
        self.partial = partial

    async def stream(self, model_id, messages, tools, output_tokens, on_text):
        self.calls += 1
        if self.calls == 1 or self.always_fail:
            if self.partial:
                await on_text("이미 표시한 문장")
            raise ModelUnavailable("timeout", before_response=True)
        await on_text("연결이 복구되어 답변을 완료했습니다.")
        return ModelReply(
            [{"text": "연결이 복구되어 답변을 완료했습니다."}],
            input_tokens=10,
            output_tokens=5,
            usd=0.1,
        )


def test_empty_response_retries_once_and_finishes_without_a_second_user_request(
    app, client, as_user, connected, enabled
):
    receipt = create(client, as_user, connected)
    model = Recoverable()
    events = run(app, model, connected, receipt["turn"]["id"])
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "completed"
    assert turn.model_calls == model.calls == 2
    assert turn.input_tokens == 10 and turn.output_tokens == 5
    assert turn.model_usd is None  # The first attempt's usage was never received.
    assert events[-2]["question"]["answer"]["message"] == "연결이 복구되어 답변을 완료했습니다."
    assert "retrying_model" in [step.step for step in turn.steps]
    assert enabled.turns.active("alice") is None
    run(app, model, connected, turn.id)
    assert model.calls == 2  # Reconnection reads the completed answer.


def test_a_second_empty_failure_stops_without_unbounded_retries(
    app, client, as_user, connected, enabled
):
    receipt = create(client, as_user, connected)
    model = Recoverable(always_fail=True)
    run(app, model, connected, receipt["turn"]["id"])
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "failed"
    assert model.calls == turn.model_calls == 2
    assert turn.model_usd is None
    assert enabled.turns.active("alice") is None


def test_retry_does_not_exceed_the_model_call_limit(app, client, as_user, connected, enabled):
    enabled.limits = AgentLimits(model_calls=1)
    receipt = create(client, as_user, connected)
    model = Recoverable()
    run(app, model, connected, receipt["turn"]["id"])
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "failed"
    assert model.calls == turn.model_calls == 1


def test_host_refuses_retry_when_text_was_already_delivered(
    app, client, as_user, connected, enabled
):
    receipt = create(client, as_user, connected)
    model = Recoverable(partial=True)
    run(app, model, connected, receipt["turn"]["id"])
    assert enabled.get(connected, receipt["turn"]["id"], "alice").status == "failed"
    assert model.calls == 1


def test_cancellation_during_retry_wait_prevents_the_second_call(
    app, client, as_user, connected, enabled, monkeypatch
):
    receipt = create(client, as_user, connected)
    model = Recoverable()
    save = enabled.save

    def cancel_on_retry(turn, **kwargs):
        save(turn, **kwargs)
        if turn.steps and turn.steps[-1].step == "retrying_model":
            enabled.cancel(connected, turn.id, "alice")

    monkeypatch.setattr(enabled, "save", cancel_on_retry)
    run(app, model, connected, receipt["turn"]["id"])
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "cancelled"
    assert model.calls == 1


def test_deadline_expiring_during_retry_wait_prevents_the_second_call(
    app, client, as_user, connected, enabled, monkeypatch
):
    from datetime import UTC, datetime, timedelta

    receipt = create(client, as_user, connected)
    model = Recoverable()
    save = enabled.save

    def expire_on_retry(turn, **kwargs):
        save(turn, **kwargs)
        if turn.steps and turn.steps[-1].step == "retrying_model":
            turn.deadline = datetime.now(UTC) - timedelta(seconds=1)

    monkeypatch.setattr(enabled, "save", expire_on_retry)
    run(app, model, connected, receipt["turn"]["id"])
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "failed"
    assert model.calls == 1


def test_real_stream_adapter_recovers_final_response_without_repeating_data_tool(
    app, client, as_user, connected, enabled, model, source_queries
):
    import json

    from botocore.exceptions import ReadTimeoutError

    from adapters.models.agent_streaming import StreamingClaudeAgentModel
    from packages.apps.answerer.tests.test_agent import TEST_COMMENTARY
    from packages.apps.answerer.tests.test_answerer import COUNTED

    model.spec = COUNTED
    source_queries.sql.clear()
    receipt = create(client, as_user, connected)
    model_id = receipt["turn"]["model_id"]
    sources = []
    requests = []

    class Source:
        closed = False

        def __init__(self, events):
            self.events = events
            sources.append(self)

        def __iter__(self):
            yield from self.events

        def close(self):
            self.closed = True

    class Client:
        def converse_stream(self, **request):
            requests.append(request)
            if len(requests) == 2:
                raise ReadTimeoutError(endpoint_url="https://private.example")
            if len(requests) == 1:
                content = [
                    {
                        "contentBlockStart": {
                            "contentBlockIndex": 0,
                            "start": {"toolUse": {"toolUseId": "ask-once", "name": "ask"}},
                        }
                    },
                    {
                        "contentBlockDelta": {
                            "contentBlockIndex": 0,
                            "delta": {
                                "toolUse": {
                                    "input": json.dumps(
                                        {"question": "결제 건수", "commentary": TEST_COMMENTARY}
                                    )
                                }
                            },
                        }
                    },
                    {"contentBlockStop": {"contentBlockIndex": 0}},
                ]
            else:
                content = [
                    {
                        "contentBlockDelta": {
                            "contentBlockIndex": 0,
                            "delta": {"text": "확인한 결제 건수를 표시했습니다."},
                        }
                    }
                ]
            return {
                "stream": Source(
                    [
                        *content,
                        {
                            "messageStop": {
                                "stopReason": "tool_use" if len(requests) == 1 else "end_turn"
                            }
                        },
                        {"metadata": {"usage": {"inputTokens": 10, "outputTokens": 5}}},
                    ]
                )
            }

    routing = StreamingClaudeAgentModel((model_id,), client=Client())
    events = run(app, routing, connected, receipt["turn"]["id"])
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "completed"
    assert len(requests) == turn.model_calls == 3
    assert len(source_queries.sql) == len(turn.question_ids) == len(turn.calls) == 1
    assert requests[1] == requests[2]
    assert all(source.closed for source in sources)
    assert turn.model_usd is None
    assert events[-2]["question"]["answer"]["message"] == "확인한 결제 건수를 표시했습니다."


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("ko", "연결 시간이 초과"),
        ("en", "response timed out"),
        ("ja", "タイムアウト"),
    ],
)
@pytest.mark.parametrize("partial", [False, True])
def test_outage_is_localized_cost_is_unknown_and_reconnect_does_not_retry(
    app,
    client,
    as_user,
    connected,
    enabled,
    language,
    expected,
    partial,
):
    receipt = create(client, as_user, connected, response_language=language)
    model = Timeout(partial)
    events = run(app, model, connected, receipt["turn"]["id"])
    question = events[-2]["question"]
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "failed" and question["status"] == "failed"
    assert expected in question["error"]
    assert turn.model_usd is None and turn.model_calls == 1
    assert turn.text == turn.draft == "" and turn.published_sections == []
    assert turn.question_ids == [] and turn.calls == []
    assert question["answer"] is None
    assert enabled.turns.active("alice") is None
    run(app, model, connected, turn.id)
    assert model.calls == 1


def test_unrelated_programming_error_keeps_the_generic_failure_message(
    app,
    client,
    as_user,
    connected,
    enabled,
):
    class Broken(Timeout):
        async def stream(self, *args):
            self.calls += 1
            raise ValueError("private implementation details")

    receipt = create(client, as_user, connected)
    model = Broken()
    events = run(app, model, connected, receipt["turn"]["id"])
    assert events[-2]["question"]["error"] == "에이전트 실행을 완료하지 못했습니다."
    assert model.calls == 1


def test_usage_received_before_a_stream_error_is_retained_in_the_failed_turn(
    app, client, as_user, connected, enabled
):
    class MeteredFailure(Timeout):
        async def stream(self, *args):
            self.calls += 1
            error = ModelUnavailable("unavailable")
            error.usage = ModelUsage(input_tokens=11, output_tokens=7, usd=0.25)
            raise error

    receipt = create(client, as_user, connected)
    run(app, MeteredFailure(), connected, receipt["turn"]["id"])
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "failed"
    assert (turn.input_tokens, turn.output_tokens, turn.model_usd) == (11, 7, 0.25)


def test_a_provider_failure_after_cancel_keeps_cancellation_authoritative(
    app,
    client,
    as_user,
    connected,
    enabled,
):
    receipt = create(client, as_user, connected)

    class CancelledThenTimeout(Timeout):
        async def stream(self, *args):
            self.calls += 1
            enabled.cancel(connected, receipt["turn"]["id"], "alice")
            raise ModelUnavailable("timeout")

    model = CancelledThenTimeout()
    run(app, model, connected, receipt["turn"]["id"])
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "cancelled" and turn.cancel_requested
    assert turn.error == turn.text == turn.draft == ""
    assert model.calls == 1


def test_a_previously_composed_answer_survives_a_temporary_repair_failure(
    app,
    client,
    as_user,
    connected,
    enabled,
):
    receipt = create(client, as_user, connected)
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    turn.composed_fallback = {"text": "Previously checked response.", "sections": []}
    enabled.turns.save(turn)
    model = Timeout()
    events = run(app, model, connected, turn.id)
    ended = enabled.get(connected, turn.id, "alice")
    assert ended.status == "completed"
    assert ended.text == "Previously checked response."
    assert events[-2]["question"]["answer"]["message"] == ended.text
    assert ended.model_usd is None and model.calls == 1
