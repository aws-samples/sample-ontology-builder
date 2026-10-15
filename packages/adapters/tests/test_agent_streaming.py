import asyncio
import threading

import pytest

from adapters.models.agent_streaming import ResponseBlocks, StreamingClaudeAgentModel

MODEL = "global.anthropic.claude-sonnet-5"


def delta(index, **value):
    return {"contentBlockDelta": {"contentBlockIndex": index, "delta": value}}


class Source:
    def __init__(self, events):
        self.events = events
        self.closed = False

    def __iter__(self):
        yield from self.events

    def close(self):
        self.closed = True


def test_text_is_delivered_before_the_model_finishes_and_reasoning_is_never_emitted():
    released = threading.Event()
    emitted = []

    def events():
        yield delta(0, reasoningContent={"text": "private reasoning"})
        yield delta(0, reasoningContent={"signature": "private-signature"})
        yield {"contentBlockStop": {"contentBlockIndex": 0}}
        yield delta(1, text="매출은 ")
        assert released.wait(2), "the client waited for the whole answer before showing text"
        yield delta(1, text="120원입니다.")
        yield {"contentBlockStop": {"contentBlockIndex": 1}}
        yield {"messageStop": {"stopReason": "end_turn"}}
        yield {"metadata": {"usage": {"inputTokens": 10, "outputTokens": 8}}}

    class Client:
        def converse_stream(self, **request):
            self.request = request
            return {"stream": source}

    source, client = Source(events()), Client()

    async def on_text(text):
        emitted.append(text)
        released.set()

    reply = asyncio.run(
        StreamingClaudeAgentModel((MODEL,), client).stream(
            MODEL,
            [],
            [],
            128,
            on_text,
        )
    )
    assert emitted == ["매출은 ", "120원입니다."]
    assert reply.content == [
        {
            "reasoningContent": {
                "reasoningText": {
                    "text": "private reasoning",
                    "signature": "private-signature",
                }
            }
        },
        {"text": "매출은 120원입니다."},
    ]
    assert reply.input_tokens == 10 and reply.output_tokens == 8
    assert source.closed
    assert client.request["inferenceConfig"] == {"maxTokens": 128}
    assert client.request["toolConfig"]["toolChoice"] == {"auto": {}}


def test_tool_arguments_are_reassembled_without_becoming_response_text():
    blocks = ResponseBlocks()
    events = [
        {
            "contentBlockStart": {
                "contentBlockIndex": 0,
                "start": {
                    "toolUse": {"toolUseId": "call-1", "name": "ask"},
                },
            }
        },
        delta(0, toolUse={"input": '{"question":"어제 '}),
        delta(0, toolUse={"input": '매출"}'}),
        {"contentBlockStop": {"contentBlockIndex": 0}},
        {"messageStop": {"stopReason": "tool_use"}},
    ]
    assert all(blocks.take(event) is None for event in events)
    assert blocks.reply(MODEL).content == [
        {"toolUse": {"toolUseId": "call-1", "name": "ask", "input": {"question": "어제 매출"}}},
    ]


def test_an_incomplete_or_error_stream_is_not_a_completed_answer():
    blocks = ResponseBlocks()
    blocks.take(delta(0, text="일부만"))
    with pytest.raises(RuntimeError, match="완료 전에"):
        blocks.reply(MODEL)
    with pytest.raises(RuntimeError, match="modelStreamErrorException"):
        blocks.take({"modelStreamErrorException": {"message": "private customer data"}})


def test_cancelling_a_text_callback_closes_the_provider_stream():
    source = Source([delta(0, text="한 문장")])

    class Client:
        def converse_stream(self, **_):
            return {"stream": source}

    async def stopped(_):
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            StreamingClaudeAgentModel((MODEL,), Client()).stream(
                MODEL,
                [],
                [],
                128,
                stopped,
            )
        )
    assert source.closed


def test_streaming_rejects_unapproved_models_before_a_network_call():
    async def unused(_):
        raise AssertionError("must not emit")

    with pytest.raises(ValueError, match="허용된"):
        asyncio.run(
            StreamingClaudeAgentModel((MODEL,), object()).stream(
                "different-provider",
                [],
                [],
                128,
                unused,
            )
        )


def test_streaming_agent_honors_selected_response_language():
    class Client:
        def converse_stream(self, **request):
            self.request = request
            return {
                "stream": Source(
                    [delta(0, text="Hello"), {"messageStop": {"stopReason": "end_turn"}}]
                )
            }

    client = Client()

    async def ignore(_):
        pass

    model = StreamingClaudeAgentModel((MODEL,), client).with_language("ja")
    asyncio.run(model.stream(MODEL, [], [], 128, ignore))
    assert "Japanese" in client.request["system"][-1]["text"]
