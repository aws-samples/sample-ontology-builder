"""Preparation and reformulation address the same mapping with different budgets."""

import io
import json

from adapters.execution import lambdas
from adapters.execution.paths import lambda_translator
from application.questions.translation import Translation


def test_a_non_object_lambda_reply_is_a_fixed_error_not_an_ill_typed_translation(monkeypatch):
    monkeypatch.setattr(lambdas, "call", lambda *_args, **_kwargs: ["private response"])
    translator = lambda_translator("translator")
    assert translator("p", 9, "SELECT ?x WHERE {}") == {"error": "ontop.invalid_response"}
    assert translator.prepare is not None
    assert translator.prepare("p", 9) == {"error": "ontop.invalid_response"}


def test_preparation_is_optional_metadata_beside_the_unchanged_translation_call(monkeypatch):
    calls = []

    def called(function, payload, **settings):
        calls.append((function, payload, settings))
        return {"ready": True} if payload.get("action") == "prepare" else {"sql": "SELECT 1"}

    monkeypatch.setattr(lambdas, "call", called)
    translator = lambda_translator("translator", timeout_s=17)
    assert isinstance(translator, Translation)
    assert translator("p", 9, "SELECT ?x WHERE {}") == {"sql": "SELECT 1"}
    assert translator.prepare is not None and translator.prepare("p", 9) == {"ready": True}
    assert calls == [
        (
            "translator",
            {"project_id": "p", "version": 9, "sparql": "SELECT ?x WHERE {}", "timeout_s": 17},
            {"read_timeout": 27},
        ),
        (
            "translator",
            {"action": "prepare", "project_id": "p", "version": 9, "timeout_s": 85},
            {"read_timeout": 95, "connect_timeout": 3},
        ),
    ]


def test_prepare_uses_one_sdk_attempt_and_a_short_connection_timeout(monkeypatch):
    configurations, payloads = [], []

    class Client:
        def invoke(self, **request):
            payloads.append(json.loads(request["Payload"]))
            return {"Payload": io.BytesIO(b'{"ready": true}')}

    def client(service, *, config):
        assert service == "lambda"
        configurations.append(config)
        return Client()

    monkeypatch.setattr(lambdas.boto3, "client", client)
    translator = lambda_translator("translator")
    assert translator.prepare is not None
    assert translator.prepare("p", 3) == {"ready": True}
    [config] = configurations
    assert config.read_timeout == 95 and config.connect_timeout == 3
    assert config.retries == {"total_max_attempts": 1}
    assert payloads == [{"action": "prepare", "project_id": "p", "version": 3, "timeout_s": 85}]


def test_existing_lambda_calls_keep_their_sdk_timeouts_and_single_attempt(monkeypatch):
    configurations = []

    class Client:
        def invoke(self, **request):
            return {"Payload": io.BytesIO(b'{"ok": true}')}

    def client(service, *, config):
        configurations.append(config)
        return Client()

    monkeypatch.setattr(lambdas.boto3, "client", client)
    assert lambdas.call("worker", {"action": "existing"}) == {"ok": True}
    [config] = configurations
    assert (config.read_timeout, config.connect_timeout) == (120, 60)
    assert config.retries == {"total_max_attempts": 1}
