from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from botocore.config import Config
from botocore.exceptions import ReadTimeoutError

from adapters.models.observed import ObservedStreamingClient
from adapters.models.prompt_cache import request_with_ttl
from core.query.execution_policy import ExecutionPolicy, using_policy
from core.query.execution_trace import Trace, in_context, span, tracing
from core.stopping import Cancelled, StoppedClient


@pytest.mark.parametrize("opened", [False, True])
def test_stream_timeout_records_transport_settings_and_failure_phase_without_private_text(opened):
    class Stream:
        def __iter__(self):
            raise ReadTimeoutError(endpoint_url="https://private.example", error="private input")
            yield  # pragma: no cover

        def close(self):
            pass

    class Client:
        meta = SimpleNamespace(
            config=Config(connect_timeout=5, read_timeout=90, retries={"total_max_attempts": 1})
        )

        def converse_stream(self, **request):
            if not opened:
                raise ReadTimeoutError(endpoint_url="https://private.example")
            return {"stream": Stream()}

    trace = Trace({"question_id": "q"})
    with tracing(trace), pytest.raises(ReadTimeoutError):
        list(ObservedStreamingClient(Client()).converse_stream(modelId="model")["stream"])
    record = trace.spans[-1]
    assert record["transport"] == {
        "connect_timeout": 5,
        "read_timeout": 90,
        "total_max_attempts": 1,
    }
    assert record["phase"] == ("streaming" if opened else "opening")
    assert record["error_type"] == "ReadTimeoutError"
    assert "private" not in str(trace.payload())


def test_stream_records_connect_failure_and_usage_and_can_close_from_another_thread():
    class Stream:
        def __iter__(self):
            yield {"contentBlockDelta": {"delta": {"text": "answer"}}}
            yield {"metadata": {"usage": {"cacheReadInputTokens": 12}}}

        def close(self):
            pass

    class Client:
        def converse_stream(self, **request):
            return {"stream": Stream()}

    trace = Trace({"question_id": "q"})
    with tracing(trace):
        stream = ObservedStreamingClient(Client()).converse_stream(modelId="model")["stream"]
        list(stream)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(stream.close).result()
    record = trace.spans[0]
    assert record["usage"]["cacheReadInputTokens"] == 12
    assert record["first_token_ms"] >= 0
    assert record["first_text_ms"] >= record["first_token_ms"]
    assert record["closed"] and record["status"] == "completed"

    class Broken:
        def converse_stream(self, **request):
            raise ValueError("private input")

    with tracing(trace), pytest.raises(ValueError):
        ObservedStreamingClient(Broken()).converse_stream(modelId="model")
    assert trace.spans[-1]["status"] == "failed"
    assert "private input" not in str(trace.payload())


def test_stream_distinguishes_first_public_text_from_private_deltas(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(
        "adapters.models.observed.time", SimpleNamespace(monotonic=lambda: clock[0])
    )
    events = [
        (0.02, {"contentBlockDelta": {"delta": {"reasoningContent": {"text": "private thought"}}}}),
        (0.03, {"contentBlockDelta": {"delta": {"toolUse": {"input": "private argument"}}}}),
        (0.04, {"contentBlockDelta": {"delta": {"text": ""}}}),
        (0.07, {"contentBlockDelta": {"delta": {"text": "private customer words"}}}),
        (0.09, {"contentBlockDelta": {"delta": {"text": "later customer words"}}}),
        (0.12, {"messageStop": {"stopReason": "tool_use"}}),
    ]

    class Stream:
        closed = 0

        def __iter__(self):
            for at, event in events:
                clock[0] = at
                yield event

        def close(self):
            self.closed += 1

    source = Stream()

    class Client:
        def converse_stream(self, **request):
            clock[0] = 0.01
            return {"stream": source}

    trace = Trace({"question_id": "q"})
    with tracing(trace):
        received = list(
            ObservedStreamingClient(Client()).converse_stream(modelId="model")["stream"]
        )
    assert all(actual is expected for actual, (_, expected) in zip(received, events, strict=True))
    assert source.closed == 1
    record = trace.spans[0]
    assert record["connect_ms"] == 10
    assert record["first_token_ms"] == 20
    assert record["first_text_ms"] == 70
    assert record["stop"] == "tool_use"
    assert record["status"] == "completed"
    for private in (
        "private thought",
        "private argument",
        "private customer words",
        "later customer words",
    ):
        assert private not in str(trace.payload())


@pytest.mark.parametrize(
    "delta",
    [
        {"reasoningContent": {"text": "private thought"}},
        {"toolUse": {"input": "private argument"}},
        {"text": ""},
    ],
)
def test_stream_without_public_text_leaves_its_timing_unknown(delta):
    class Stream:
        def __iter__(self):
            yield {"contentBlockDelta": {"delta": delta}}
            yield {"messageStop": {"stopReason": "end_turn"}}

        def close(self):
            pass

    class Client:
        def converse_stream(self, **request):
            return {"stream": Stream()}

    trace = Trace({"question_id": "q"})
    with tracing(trace):
        list(ObservedStreamingClient(Client()).converse_stream(modelId="model")["stream"])
    record = trace.spans[0]
    assert record["first_token_ms"] >= 0
    assert "first_text_ms" not in record
    assert record["stop"] == "end_turn"


def test_plain_thread_pool_keeps_the_requests_trace_and_policy():
    trace = Trace({"question_id": "q"})
    with tracing(trace):

        def work():
            with span("sql"):
                pass

        bound = in_context(work)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: bound(), range(2)))
    assert len(trace.spans) == 2


def test_ttl_is_opt_in_supported_and_ordered_without_changing_prompt_content():
    request = {
        "modelId": "global.anthropic.claude-sonnet-5-5",
        "system": [{"text": "knowledge"}, {"cachePoint": {"type": "default"}}],
    }
    assert request_with_ttl(request) is request
    with using_policy(ExecutionPolicy(ttl="1h")):
        changed = request_with_ttl(request)
        assert changed["system"][1]["cachePoint"]["ttl"] == "1h"
        assert changed["system"][0] == request["system"][0]
        unknown = request | {"modelId": "unknown-model"}
        assert request_with_ttl(unknown) is unknown
    assert "ttl" not in request["system"][1]["cachePoint"]


def test_cancelled_correction_does_not_start_another_model_call():
    class Client:
        calls = 0

        def converse(self, **request):
            self.calls += 1
            return {}

    original = Client()
    client = StoppedClient(original, lambda: original.calls > 0)
    client.converse()
    with pytest.raises(Cancelled):
        client.converse()
    assert original.calls == 1
