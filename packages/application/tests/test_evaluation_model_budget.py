from datetime import UTC, date, datetime

import pytest

from adapters.models.observed import ObservedClient, ObservedStreamingClient
from application.knowledge.evaluation_control import BudgetExhausted, EvaluationControl
from application.knowledge.evaluation_models import EvaluationRun
from application.knowledge.evaluation_store import InMemoryEvaluationRepository
from core.model_budget import using_budget

REQUEST = {
    "modelId": "global.anthropic.claude-sonnet-5-5",
    "messages": [{"role": "user", "content": [{"text": "synthetic question"}]}],
    "inferenceConfig": {"maxTokens": 10},
}


def controller(limit):
    store = InMemoryEvaluationRepository()
    run = EvaluationRun(
        id="run",
        project_id="p",
        requested_by="u",
        created_at=datetime.now(UTC),
        base_version=1,
        model_id=REQUEST["modelId"],
        candidate_model_id=REQUEST["modelId"],
        cases=[],
        today=date(2026, 10, 18),
        max_model_micros=limit,
    )
    store.create_run(run)
    assert store.claim_run("p", "run")
    run = store.get_run("p", "run")
    return EvaluationControl(store, run, lambda: 1000, lambda _: True), store


def test_refused_before_provider_and_missing_usage_keeps_the_reservation():
    control, store = controller(1)

    class Provider:
        calls = 0

        def converse(self, **kwargs):
            self.calls += 1
            return {}

    provider = Provider()
    with using_budget(control), pytest.raises(BudgetExhausted):
        ObservedClient(provider).converse(**REQUEST)
    assert provider.calls == 0
    control.run.max_model_micros = 1_000_000
    with using_budget(control):
        ObservedClient(provider).converse(**REQUEST)
    assert control.run.model_unknown_micros > 0
    assert control.run.model_reserved_micros == 0
    assert store.get_run("p", "run").model_unknown_micros == control.run.model_unknown_micros
    control.run.max_model_micros = control.run.model_unknown_micros
    with using_budget(control), pytest.raises(BudgetExhausted):
        ObservedClient(provider).converse(**REQUEST)
    assert provider.calls == 1


def test_stream_usage_is_charged_once_even_when_close_is_called_again():
    control, store = controller(1_000_000)

    class Stream:
        def __iter__(self):
            yield {"metadata": {"usage": {"inputTokens": 5, "outputTokens": 2}}}

        def close(self):
            pass

    class Provider:
        def converse_stream(self, **kwargs):
            return {"stream": Stream()}

    with using_budget(control):
        stream = ObservedStreamingClient(Provider()).converse_stream(**REQUEST)["stream"]
        list(stream)
        spent = control.run.model_spent_micros
        stream.close()
    assert spent > 0 and control.run.model_spent_micros == spent
    assert control.run.model_reserved_micros == 0
    assert store.get_run("p", "run").model_spent_micros == spent
