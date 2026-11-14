"""Provider outages are safe port errors, never implicit extra model requests."""

import asyncio

import pytest
from botocore.exceptions import (
    ClientError,
    EndpointConnectionError,
    EventStreamError,
    NoCredentialsError,
    ReadTimeoutError,
)

from adapters.models.agent_chat import AGENT_READ_TIMEOUT_SECONDS, ClaudeAgentModel
from adapters.models.agent_streaming import StreamingClaudeAgentModel
from application.questions.agent_errors import ModelUnavailable
from application.questions.agent_service import LEASE_SECONDS

MODEL = "global.anthropic.claude-sonnet-5"
PRIVATE = "https://private.example/secret-input"


class Source:
    def __init__(self, events):
        self.events = events
        self.closed = False

    def __iter__(self):
        yield from self.events

    def close(self):
        self.closed = True


class Client:
    def __init__(self, error=None, source=None):
        self.error, self.source, self.calls = error, source, 0

    def converse_stream(self, **request):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return {"stream": self.source}

    def converse(self, **request):
        self.calls += 1
        raise self.error


def stream(client, emitted):
    async def receive(text):
        emitted.append(text)

    return asyncio.run(
        StreamingClaudeAgentModel((MODEL,), client).stream(
            MODEL,
            [],
            [],
            128,
            receive,
        )
    )


@pytest.mark.parametrize("model_type", [ClaudeAgentModel, StreamingClaudeAgentModel])
def test_default_transport_allows_a_slow_first_response_without_retrying_or_outliving_lease(
    model_type, monkeypatch
):
    client, constructed = Client(), []

    def make_client(config, *, streaming):
        constructed.append((config, streaming))
        return client

    monkeypatch.setattr("adapters.models.agent_chat.model_client", make_client)
    model = model_type((MODEL,))
    assert model.client is client and len(constructed) == 1
    config, streaming = constructed[0]
    assert streaming is True
    assert config.read_timeout == AGENT_READ_TIMEOUT_SECONDS == 90
    assert config.connect_timeout == 5
    assert config.retries == {"total_max_attempts": 1, "mode": "standard"}
    assert LEASE_SECONDS - config.read_timeout >= 30
    assert config.connect_timeout + config.read_timeout < LEASE_SECONDS


@pytest.mark.parametrize("model_type", [ClaudeAgentModel, StreamingClaudeAgentModel])
def test_injected_transport_and_language_clone_keep_the_callers_timeout(model_type, monkeypatch):
    def forbidden_client(*args, **kwargs):
        pytest.fail("An injected client must not create another transport")

    monkeypatch.setattr("adapters.models.agent_chat.model_client", forbidden_client)
    client = Client()
    model = model_type((MODEL,), client=client)
    assert model.client is client
    assert model.with_language("ko").client.client is client


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (ReadTimeoutError(endpoint_url=PRIVATE), "timeout"),
        (EndpointConnectionError(endpoint_url=PRIVATE), "connection"),
        (
            ClientError(
                {"Error": {"Code": "ServiceUnavailableException", "Message": PRIVATE}}, "Converse"
            ),
            "unavailable",
        ),
    ],
)
def test_pre_response_provider_error_is_sanitized_without_retry(error, reason, streaming):
    client = Client(error)
    with pytest.raises(ModelUnavailable) as caught:
        if streaming:
            stream(client, [])
        else:
            asyncio.run(ClaudeAgentModel((MODEL,), client).complete(MODEL, [], [], 128))
    assert caught.value.reason == reason
    assert caught.value.before_response
    assert PRIVATE not in str(caught.value)
    assert client.calls == 1


def test_partial_stream_timeout_closes_one_request_without_repeating_text():
    def events():
        yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "partial"}}}
        raise ReadTimeoutError(endpoint_url=PRIVATE)

    source = Source(events())
    client, emitted = Client(source=source), []
    with pytest.raises(ModelUnavailable) as caught:
        stream(client, emitted)
    assert caught.value.reason == "timeout"
    assert not caught.value.before_response
    assert emitted == ["partial"] and client.calls == 1 and source.closed


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(
    "error",
    [
        NoCredentialsError(),
        ClientError(
            {"Error": {"Code": "ValidationException", "Message": "invalid request"}}, "Converse"
        ),
        ClientError({"Error": {"Code": "AccessDeniedException", "Message": "denied"}}, "Converse"),
        ValueError("adapter bug"),
    ],
)
def test_credentials_request_and_programming_errors_are_not_temporary_provider_outages(
    error, streaming
):
    client = Client(error)
    with pytest.raises(type(error)) as caught:
        if streaming:
            stream(client, [])
        else:
            asyncio.run(ClaudeAgentModel((MODEL,), client).complete(MODEL, [], [], 128))
    assert caught.value is error
    assert client.calls == 1


def test_host_callback_timeout_is_not_relabelled_as_a_model_timeout():
    source = Source(
        [
            {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "one"}}},
        ]
    )
    client = Client(source=source)
    error = ReadTimeoutError(endpoint_url="https://host-storage.example")

    async def callback(_text):
        raise error

    with pytest.raises(ReadTimeoutError) as caught:
        asyncio.run(
            StreamingClaudeAgentModel((MODEL,), client).stream(
                MODEL,
                [],
                [],
                128,
                callback,
            )
        )
    assert caught.value is error and source.closed and client.calls == 1


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        ("throttlingException", "unavailable"),
        ("serviceUnavailableException", "unavailable"),
        ("internalServerException", "unavailable"),
        ("modelStreamErrorException", "unavailable"),
        ("modelTimeoutException", "timeout"),
    ],
)
@pytest.mark.parametrize("raised_by_sdk", [False, True])
def test_lowercase_stream_errors_are_classified_without_leaking_provider_text(
    code, reason, raised_by_sdk
):
    def events():
        if raised_by_sdk:
            raise EventStreamError({"Error": {"Code": code, "Message": PRIVATE}}, "ConverseStream")
        yield {code: {"message": PRIVATE}}

    source = Source(events())
    with pytest.raises(ModelUnavailable) as caught:
        stream(Client(source=source), [])
    assert caught.value.reason == reason
    assert caught.value.before_response
    assert caught.value.usage is None
    assert PRIVATE not in str(caught.value) and source.closed


@pytest.mark.parametrize("known", [False, True])
def test_a_failed_stream_counts_received_usage_once_or_explicitly_marks_it_unknown(
    known, monkeypatch
):
    from adapters.models import agent_streaming

    counted, unknown = [], []
    monkeypatch.setattr(agent_streaming, "spent", lambda *args: counted.append(args))
    monkeypatch.setattr(agent_streaming, "unmeasured", lambda *args: unknown.append(args))
    events = (
        [
            {"metadata": {"usage": {"inputTokens": 11, "outputTokens": 7}}},
        ]
        if known
        else []
    )
    source = Source([*events, {"throttlingException": {"message": PRIVATE}}])
    with pytest.raises(ModelUnavailable) as caught:
        stream(Client(source=source), [])
    if known:
        assert not caught.value.before_response
        assert len(counted) == 1 and unknown == []
        tokens, model, engine = counted[0]
        assert (tokens["input"], tokens["output"], model, engine) == (11, 7, MODEL, "agent_chat")
        usage = caught.value.usage
        assert usage is not None and (usage.input_tokens, usage.output_tokens) == (11, 7)
        assert usage.usd is not None and usage.usd > 0
    else:
        assert caught.value.before_response
        assert counted == [] and unknown == [(MODEL, "agent_chat")]
        assert caught.value.usage is None


@pytest.mark.parametrize(
    "event",
    [
        {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}},
        {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": ""}}},
        {
            "contentBlockDelta": {
                "contentBlockIndex": 0,
                "delta": {"reasoningContent": {"text": "private"}},
            }
        },
        {"messageStop": {"stopReason": "end_turn"}},
        {"metadata": {"usage": {"inputTokens": 10, "outputTokens": 1}}},
    ],
)
def test_any_started_content_or_usage_prevents_retry_even_without_public_text(event):
    def events():
        yield event
        raise ReadTimeoutError(endpoint_url=PRIVATE)

    with pytest.raises(ModelUnavailable) as caught:
        stream(Client(source=Source(events())), [])
    assert not caught.value.before_response


def test_message_start_alone_does_not_prevent_recovering_an_empty_response():
    def events():
        yield {"messageStart": {"role": "assistant"}}
        raise ReadTimeoutError(endpoint_url=PRIVATE)

    with pytest.raises(ModelUnavailable) as caught:
        stream(Client(source=Source(events())), [])
    assert caught.value.before_response


@pytest.mark.parametrize("known", [False, True])
def test_streams_owned_by_an_evaluation_do_not_emit_a_second_cost_metric(known, monkeypatch):
    from adapters.models import agent_streaming

    counted = []
    monkeypatch.setattr(agent_streaming, "spent", lambda *args: counted.append(args))
    monkeypatch.setattr(agent_streaming, "unmeasured", lambda *args: counted.append(args))
    events = [{"messageStop": {"stopReason": "end_turn"}}]
    if known:
        events.append({"metadata": {"usage": {"inputTokens": 11, "outputTokens": 7}}})

    async def ignore(_text):
        pass

    reply = asyncio.run(
        StreamingClaudeAgentModel((MODEL,), Client(source=Source(events)), engine=None).stream(
            MODEL, [], [], 128, ignore
        )
    )
    assert counted == []
    assert (reply.usd is not None) is known
