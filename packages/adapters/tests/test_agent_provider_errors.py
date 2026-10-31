"""Provider outages are safe port errors, never implicit extra model requests."""

import asyncio

import pytest
from botocore.exceptions import (
    ClientError,
    EndpointConnectionError,
    NoCredentialsError,
    ReadTimeoutError,
)

from adapters.models.agent_chat import ClaudeAgentModel
from adapters.models.agent_streaming import StreamingClaudeAgentModel
from application.questions.agent_errors import ModelUnavailable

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
