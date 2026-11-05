"""A provider outage is clearly reported while normal withdrawal and resume rules hold."""

import pytest

from application.questions.agent_errors import ModelUnavailable, ModelUsage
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
