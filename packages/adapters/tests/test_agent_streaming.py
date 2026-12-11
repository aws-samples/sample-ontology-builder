import asyncio
import json
import logging
import threading

import pytest

from adapters.models.agent_chat import ClaudeAgentModel
from adapters.models.agent_streaming import (
    ComposeBlocks,
    ComposedSections,
    ResponseBlocks,
    StreamingClaudeAgentModel,
)
from application.questions.agent_errors import ModelUnavailable
from application.questions.answer_grounding import GroundedAnswer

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
    with pytest.raises(ModelUnavailable, match=r"agent\.model_unavailable"):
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


def compose_tool():
    return {
        "toolSpec": {
            "name": "compose_answer",
            "description": "Answer from evidence.",
            "inputSchema": {"json": GroundedAnswer.model_json_schema()},
        }
    }


def section(text="허용된 네트워크를 확인하세요.", references=None):
    return {"text": text, "references": references or ["doc-1"]}


def compose_json(*pieces):
    return json.dumps({"sections": pieces}, ensure_ascii=False)


def tool_start(name="compose_answer", index=0):
    return {
        "contentBlockStart": {
            "contentBlockIndex": index,
            "start": {"toolUse": {"toolUseId": "compose-1", "name": name}},
        }
    }


class ComposeClient:
    def __init__(self, events):
        self.source = Source(events)
        self.requests = []

    def converse_stream(self, **request):
        self.requests.append(request)
        return {"stream": self.source}


def compose(client, callback, *, tools=None):
    return asyncio.run(
        StreamingClaudeAgentModel((MODEL,), client).stream_compose(
            MODEL,
            [
                {
                    "role": "assistant",
                    "content": [
                        {
                            "toolUse": {
                                "toolUseId": "read-1",
                                "name": "read",
                                "input": {"id": "doc-1"},
                            }
                        }
                    ],
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "toolResult": {
                                "toolUseId": "read-1",
                                "content": [{"json": {"id": "doc-1"}}],
                            }
                        }
                    ],
                },
            ],
            [compose_tool()] if tools is None else tools,
            4096,
            callback,
        )
    )


@pytest.mark.parametrize("width", [1, 2, 7, 4096])
def test_compose_parser_handles_every_boundary_and_json_escapes(width):
    pieces = [
        section('네트워크 { "유형": ["Wi-Fi"] }\n경로 C:\\files\\new. 😀'),
        {"references": ['doc-"2"'], "text": "두 번째 단락"},
    ]
    # Include escaped field names and Unicode surrogate pairs as a valid provider may.
    raw = json.dumps({"sections": pieces}).replace('"sections"', '"\\u0073ections"')
    parser = ComposedSections()
    emitted = []
    for start in range(0, len(raw), width):
        emitted.extend(parser.take(raw[start : start + width]))
    assert emitted == pieces
    assert parser.answer() == {"sections": pieces}


def test_compose_parser_waits_for_references_and_complete_object():
    parser = ComposedSections()
    assert parser.take('{"sections":[{"text":"A complete sentence.",') == []
    assert parser.take('"references":["doc-1"]') == []
    assert parser.take("}") == [section("A complete sentence.")]
    assert parser.take("]}") == []
    assert parser.answer() == {"sections": [section("A complete sentence.")]}


@pytest.mark.parametrize(
    "raw",
    [
        '{"procedure_asked":true,"sections":[{"text":"Step one.","references":["doc-1"]}]}',
        '{"sections":[{"text":"Step one.","references":["doc-1"]}], "procedure_asked" : true}',
    ],
)
def test_compose_parser_reads_whether_a_procedure_is_asked_beside_the_sections(raw):
    # compose_answer's input carries procedure_asked (answer_grounding.GroundedAnswer) in
    # whichever order the model writes it; the coverage check reads it from the call.
    for size in (1, 3, len(raw)):
        parser = ComposedSections()
        for start in range(0, len(raw), size):
            parser.take(raw[start : start + size])
        assert parser.answer() == {"sections": [section("Step one.")], "procedure_asked": True}


@pytest.mark.parametrize(
    "raw",
    [
        '{"procedure_asked":"yes","sections":[{"text":"answer","references":["doc-1"]}]}',
        '{"procedure_asked":true,"procedure_asked":false,"sections":[]}',
        '{"other":true,"sections":[{"text":"answer","references":["doc-1"]}]}',
    ],
)
def test_compose_parser_refuses_a_flag_not_a_boolean_twice_or_another_key(raw):
    parser = ComposedSections()
    with pytest.raises(ValueError):
        parser.take(raw)
        parser.answer()


@pytest.mark.parametrize(
    "raw",
    [
        '{"sections":[{"text":"first","text":"replacement","references":["doc-1"]}]}',
        '{"sections":[{"text":"answer","references":["doc-1",]}]}',
        '{"sections":[{"text":"bad\\escape","references":["doc-1"]}]}',
        '{"sections":[{"text":"answer","references":["doc-1"]},]}',
        '{"sections":[{"text":"answer","references":["doc-1"]}],"sections":[]}',
        '{"sections":[{"text":"answer","references":["doc-1"]}]}{"sections":[]}',
        '{"sections":[{"text":"answer","references":["doc-1"]}',
        '{"other":[]}',
        '{"sections":[{"text":"bad\\ud800","references":["doc-1"]}]}',
        '```json\n{"sections":[]}\n```',
    ],
)
def test_compose_parser_refuses_malformed_or_repaired_answers(raw):
    parser = ComposedSections()
    with pytest.raises(ValueError):
        parser.take(raw)
        parser.answer()


def test_compose_parser_bounds_its_input_bytes():
    with pytest.raises(ValueError):
        ComposedSections().take('{"sections":[{"text":"' + "가" * 54_000)


# Answers the schema refuses (AnswerPiece, GroundedAnswer and resolve's display budget):
# each written whole, the sections released before the refused one, the fields said.
REFUSED_BY_ITS_SCHEMA = [
    ('{"sections":[]}', 0, "sections"),
    ('{"procedure_asked":true}', 0, "sections"),
    ('{"sections":[{"text":"answer"}]}', 0, "references"),
    ('{"sections":[{"references":["doc-1"]}]}', 0, "text"),
    ('{"sections":[{"text":"","references":["doc-1"]}]}', 0, "text"),
    ('{"sections":[{"text":"answer","references":[]}]}', 0, "references"),
    ('{"sections":[{"text":"answer","references":"doc-1"}]}', 0, "references"),
    ('{"sections":[{"text":"answer","references":[1]}]}', 0, "references"),
    ('{"sections":[{"text":"answer","references":[{"id":"doc-1"}]}]}', 0, "references"),
    ('{"sections":[{"text":"answer","references":["doc-1"],"secret":"private"}]}', 0, "extra"),
    ('{"sections":[{"text":1,"references":["doc-1"],"secret":"private"}]}', 0, "extra,text"),
    (compose_json(section("x" * 6001)), 0, "text"),
    (compose_json(section(references=[f"doc-{i}" for i in range(21)])), 0, "references"),
    (compose_json(section(), section("x" * 6001)), 1, "text"),
    (compose_json(*[section("x" * 5500) for _ in range(3)]), 2, "text"),
    (compose_json(*[section() for _ in range(13)]), 12, "sections"),
]


def read_turn():
    """A turn that read the documents the sections cite (answer_grounding.references)."""
    from types import SimpleNamespace

    return SimpleNamespace(
        graph_references={},
        source_revisions={f"doc-{i}": {"analysis_version": 1} for i in range(21)},
        calls=[],
        question_ids=[],
        knowledge_version=1,
    )


@pytest.mark.parametrize(("raw", "released", "fields"), REFUSED_BY_ITS_SCHEMA)
@pytest.mark.parametrize("width", [1, 7, 100_000])
def test_an_answer_its_schema_refuses_is_given_back_whole_for_the_host_to_refuse(
    raw, released, fields, width, caplog
):
    from application.questions.answer_grounding import resolve

    parser = ComposedSections()
    emitted = []
    with caplog.at_level(logging.WARNING, logger="adapters.models.agent_streaming"):
        for start in range(0, len(raw), width):
            emitted.extend(parser.take(raw[start : start + width]))
        written = parser.answer()
    # The sections before it stand; none after it is released.
    assert emitted == json.loads(raw).get("sections", [])[:released]
    # As written, never repaired: the host refuses it as it refuses it unstreamed.
    assert written == json.loads(raw)
    with pytest.raises(ValueError):
        resolve(read_turn(), written)
    assert caplog.messages == [f"compose.section_unread index={released} fields={fields}"]


def test_what_the_schema_refused_is_said_in_the_trace_by_its_fields_names_alone(caplog):
    from core.query.execution_trace import Trace, tracing

    secret = "PRIVATE_DOCUMENT_PHRASE"
    trace = Trace({"question_id": "q", "turn_id": "t"})
    written = '{"sections":[{"text":"' + secret + '","references":[{"secret":"' + secret + '"}]}]}'
    with tracing(trace), caplog.at_level(logging.WARNING):
        parser = ComposedSections()
        assert parser.take(written) == []
        assert parser.answer() == json.loads(written)
    (span,) = [s for s in trace.spans if s["kind"] == "compose.section"]
    assert span["status"] == "failed" and span["error_type"] == "ValidationError"
    assert (span["index"], span["unread"]) == (0, ["references"])
    assert secret not in json.dumps(trace.spans) and secret not in caplog.text


def test_compose_parser_callback_values_cannot_mutate_the_final_answer():
    parser = ComposedSections()
    published = parser.take(compose_json(section()))
    published[0]["references"].clear()
    published[0]["text"] = "changed"
    assert parser.answer() == {"sections": [section()]}


def test_compose_releases_a_section_before_completion_and_never_raw_json_or_reasoning():
    released = threading.Event()
    emitted = []
    first, second = section(), section("저장 공간과 다운로드 시간대를 확인하세요.")

    def events():
        yield delta(0, reasoningContent={"text": "private reasoning"})
        yield delta(0, reasoningContent={"signature": "private signature"})
        yield {"contentBlockStop": {"contentBlockIndex": 0}}
        yield delta(1, text='{"sections":[' + json.dumps(first))
        assert released.wait(2), "the section was held until the entire answer completed"
        yield delta(1, text="," + json.dumps(second) + "]}")
        yield {"contentBlockStop": {"contentBlockIndex": 1}}
        yield {"messageStop": {"stopReason": "end_turn"}}
        yield {
            "metadata": {
                "usage": {
                    "inputTokens": 10,
                    "outputTokens": 100,
                    "cacheReadInputTokens": 20,
                    "cacheWriteInputTokens": 5,
                }
            }
        }

    async def published(piece):
        emitted.append(piece)
        released.set()

    client = ComposeClient(events())
    reply = compose(client, published, tools=[{"toolSpec": {"name": "read"}}, compose_tool()])
    assert emitted == [first, second]
    tool_id = reply.content[-1]["toolUse"]["toolUseId"]
    assert tool_id.startswith("compose_")
    assert reply.content[-1] == {
        "toolUse": {
            "toolUseId": tool_id,
            "name": "compose_answer",
            "input": {"sections": [first, second]},
        }
    }
    assert len(reply.content) == 2 and "reasoningContent" in reply.content[0]
    assert reply.input_tokens == 35 and reply.output_tokens == 100
    assert reply.stop == "tool_use" and client.source.closed
    assert len(client.requests) == 1
    request = client.requests[0]
    assert "toolConfig" not in request
    assert request["outputConfig"]["textFormat"]["type"] == "json_schema"
    assert (
        request["outputConfig"]["textFormat"]["structure"]["jsonSchema"]["name"] == "compose_answer"
    )
    assert request["inferenceConfig"] == {"maxTokens": 4096}
    assert all(
        "toolUse" not in block and "toolResult" not in block
        for message in request["messages"]
        for block in message["content"]
    )


def test_compose_uses_asked_as_chosen_call_when_schema_has_no_strict_form():
    tool = compose_tool()
    tool["toolSpec"]["inputSchema"]["json"]["additionalProperties"] = {"type": "string"}
    first = section()
    client = ComposeClient(
        [
            delta(0, text="This text is outside the answer and must stay private."),
            {"contentBlockStop": {"contentBlockIndex": 0}},
            tool_start(index=1),
            delta(1, toolUse={"input": '{"sections":['}),
            delta(1, toolUse={"input": json.dumps(first) + "]}"}),
            {"contentBlockStop": {"contentBlockIndex": 1}},
            {"messageStop": {"stopReason": "tool_use"}},
        ]
    )
    emitted = []

    async def published(piece):
        emitted.append(piece)

    reply = compose(client, published, tools=[tool])
    assert emitted == [first]
    assert reply.content == [
        {
            "toolUse": {
                "toolUseId": "compose-1",
                "name": "compose_answer",
                "input": {"sections": [first]},
            }
        }
    ]
    assert len(client.requests) == 1 and client.source.closed
    request = client.requests[0]
    assert request["toolConfig"]["toolChoice"] == {"auto": {}}
    assert "outputConfig" not in request
    assert "compose_answer" in request["system"][-1]["text"]


@pytest.mark.parametrize("structured", [True, False])
def test_compose_gives_back_a_section_its_schema_refuses_in_the_call_as_written(structured):
    # A text past 6,000 characters (a bound structured output does not hold): the section
    # before it is released, none from it on, and the call is the answer as written, for
    # compose_answer's execution to refuse as it refuses the answer composed unstreamed.
    first, refused, after = section(), section("x" * 6001), section("이후 단락")
    written = compose_json(first, refused, after)
    tool = compose_tool()
    if structured:
        events = [delta(0, text=written[:30]), delta(0, text=written[30:])]
        stop = "end_turn"
    else:
        tool["toolSpec"]["inputSchema"]["json"]["additionalProperties"] = {"type": "string"}
        events = [
            tool_start(index=0),
            delta(0, toolUse={"input": written[:30]}),
            delta(0, toolUse={"input": written[30:]}),
        ]
        stop = "tool_use"
    events += [
        {"contentBlockStop": {"contentBlockIndex": 0}},
        {"messageStop": {"stopReason": stop}},
        {"metadata": {"usage": {"inputTokens": 10, "outputTokens": 2000}}},
    ]
    emitted = []

    async def published(piece):
        emitted.append(piece)

    client = ComposeClient(events)
    reply = compose(client, published, tools=[tool])
    assert emitted == [first]
    (call,) = [block["toolUse"] for block in reply.content if "toolUse" in block]
    assert call["name"] == "compose_answer" and call["input"] == json.loads(written)
    assert reply.stop == "tool_use" and reply.output_tokens == 2000
    assert len(client.requests) == 1 and client.source.closed


@pytest.mark.parametrize("structured", [True, False])
def test_compose_cut_input_preserves_max_tokens_and_usage_without_raw_or_repaired_output(
    structured,
):
    tool = compose_tool()
    if not structured:
        tool["toolSpec"]["inputSchema"]["json"]["additionalProperties"] = True
    fragment = '{"sections":[{"text":"unfinished'
    events = [
        delta(0, text=fragment) if structured else delta(0, toolUse={"input": fragment}),
        {"contentBlockStop": {"contentBlockIndex": 0}},
        {"messageStop": {"stopReason": "max_tokens"}},
        {"metadata": {"usage": {"inputTokens": 2, "outputTokens": 4096}}},
    ]
    if not structured:
        events.insert(0, tool_start())
    client = ComposeClient(events)

    async def unexpected(_):
        raise AssertionError("must not publish incomplete input")

    reply = compose(client, unexpected, tools=[tool])
    assert reply.content == [] and reply.stop == "max_tokens"
    assert reply.input_tokens == 2 and reply.output_tokens == 4096
    assert len(client.requests) == 1 and client.source.closed


@pytest.mark.parametrize("stop", [None, "end_turn"])
def test_compose_disconnected_or_invalid_complete_answer_fails_closed(stop):
    events = [delta(0, text='{"sections":[{"text":"unfinished')]
    if stop:
        events.append({"messageStop": {"stopReason": stop}})
    client = ComposeClient(events)

    async def unexpected(_):
        raise AssertionError("must not publish incomplete input")

    with pytest.raises((RuntimeError, ValueError)):
        compose(client, unexpected)
    assert len(client.requests) == 1 and client.source.closed


@pytest.mark.parametrize("structured", [True, False])
def test_compose_refuses_a_different_tool_before_publishing(structured):
    tool = compose_tool()
    if not structured:
        tool["toolSpec"]["inputSchema"]["json"]["additionalProperties"] = True
    client = ComposeClient([tool_start("other_tool")])

    async def unexpected(_):
        raise AssertionError("must not publish a different tool")

    with pytest.raises(ValueError, match="composition tool"):
        compose(client, unexpected, tools=[tool])
    assert len(client.requests) == 1 and client.source.closed


def test_compose_callback_cancellation_closes_the_only_provider_request():
    client = ComposeClient([delta(0, text=compose_json(section()))])

    async def cancelled(_):
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        compose(client, cancelled)
    assert len(client.requests) == 1 and client.source.closed


def test_compose_honors_selected_language():
    client = ComposeClient(
        [
            delta(0, text=compose_json(section())),
            {"messageStop": {"stopReason": "end_turn"}},
        ]
    )

    async def ignore(_):
        pass

    model = StreamingClaudeAgentModel((MODEL,), client).with_language("en")
    asyncio.run(model.stream_compose(MODEL, [], [compose_tool()], 4096, ignore))
    assert "English" in client.requests[0]["system"][-1]["text"]


@pytest.mark.parametrize("tools", [[], [compose_tool(), compose_tool()]])
def test_compose_requires_one_schema_before_opening_a_request(tools):
    client = ComposeClient([])

    async def unexpected(_):
        raise AssertionError("must not publish")

    with pytest.raises(ValueError, match="exactly one"):
        compose(client, unexpected, tools=tools)
    assert not client.requests


def test_streamed_compositions_have_distinct_tool_ids_stable_within_each_response():
    ids = []
    for _ in range(2):
        blocks = ComposeBlocks(structured=True)
        expected = blocks.tool_id
        blocks.take(delta(0, text=compose_json(section())))
        blocks.take({"messageStop": {"stopReason": "end_turn"}})
        reply = blocks.reply(MODEL)
        actual = reply.content[-1]["toolUse"]["toolUseId"]
        assert actual == expected
        ids.append(actual)
    assert ids[0] != ids[1]


@pytest.mark.parametrize("name", ["compose_answer", "another_tool"])
def test_chosen_composition_refuses_additional_tools_without_another_public_section(name):
    blocks = ComposeBlocks(structured=False)
    blocks.take(tool_start())
    assert blocks.take(delta(0, toolUse={"input": compose_json(section())})) == [section()]
    with pytest.raises(ValueError, match=r"^Invalid composition tool\.$"):
        blocks.take(tool_start(name, index=1))


def test_composition_parser_errors_do_not_echo_private_input():
    secret = "PRIVATE_DOCUMENT_PHRASE"
    # A key written twice: refused, never one of them kept (a section the schema refuses
    # raises nothing: test_what_the_schema_refused_is_said_in_the_trace_...).
    malformed = (
        '{"sections":[{"text":"' + secret + '","text":"' + secret + '","references":["d"]}]}'
    )
    with pytest.raises(ValueError) as failure:
        ComposedSections().take(malformed)
    assert secret not in str(failure.value)


def test_unknown_tool_input_index_fails_closed_before_parsing_private_input():
    blocks = ComposeBlocks(structured=False)
    with pytest.raises(ValueError, match=r"^Invalid composition tool\.$"):
        blocks.take(delta(7, toolUse={"input": compose_json(section())}))


@pytest.mark.parametrize(
    "model_id",
    [
        "anthropic.claude-sonnet-5-5",
        "global.anthropic.claude-sonnet-5-5",
        "apac.anthropic.claude-sonnet-5-5",
    ],
)
@pytest.mark.parametrize("enabled", [False, True])
def test_low_latency_composition_is_explicit_and_only_changes_supported_model_thinking(
    model_id, enabled
):
    client = ComposeClient(
        [
            delta(0, text=compose_json(section())),
            {"messageStop": {"stopReason": "end_turn"}},
        ]
    )
    published = []

    async def publish(piece):
        published.append(piece)

    reply = asyncio.run(
        StreamingClaudeAgentModel((model_id,), client).stream_compose(
            model_id, [], [compose_tool()], 4096, publish, low_latency=enabled
        )
    )
    assert len(client.requests) == 1 and client.source.closed
    assert published == [section()]
    assert reply.content[-1]["toolUse"]["input"] == {"sections": [section()]}
    request = client.requests[0]
    assert "toolConfig" not in request and "outputConfig" in request
    assert request["inferenceConfig"] == {"maxTokens": 4096}
    if enabled:
        assert request["additionalModelRequestFields"] == {"thinking": {"type": "between_tools"}}
    else:
        assert "additionalModelRequestFields" not in request


@pytest.mark.parametrize(
    "model_id",
    [
        MODEL,
        "global.anthropic.claude-opus-5-5",
        "global.anthropic.claude-haiku-5-5",
        "global.anthropic.claude-sonnet-5-5:other-version",
    ],
)
def test_low_latency_composition_does_not_send_sonnet_specific_settings_to_other_models(model_id):
    client = ComposeClient(
        [
            delta(0, text=compose_json(section())),
            {"messageStop": {"stopReason": "end_turn"}},
        ]
    )

    async def ignore(_):
        pass

    asyncio.run(
        StreamingClaudeAgentModel((model_id,), client).stream_compose(
            model_id, [], [compose_tool()], 4096, ignore, low_latency=True
        )
    )
    assert len(client.requests) == 1
    assert "additionalModelRequestFields" not in client.requests[0]


def test_supported_model_composition_stays_adaptive_when_caller_uses_the_default():
    model_id = "global.anthropic.claude-sonnet-5-5"
    client = ComposeClient(
        [
            delta(0, text=compose_json(section())),
            {"messageStop": {"stopReason": "end_turn"}},
        ]
    )

    async def ignore(_):
        pass

    asyncio.run(
        StreamingClaudeAgentModel((model_id,), client).stream_compose(
            model_id, [], [compose_tool()], 4096, ignore
        )
    )
    assert "additionalModelRequestFields" not in client.requests[0]


def test_low_latency_preserves_other_prepared_model_settings(monkeypatch):
    from adapters.models import agent_streaming

    prepare = agent_streaming.asked_as
    existing = {"output_config": {"effort": "medium"}, "another_setting": {"value": 3}}

    def prepared_with_settings(request, spec):
        return prepare(request, spec) | {"additionalModelRequestFields": existing}

    monkeypatch.setattr(agent_streaming, "asked_as", prepared_with_settings)
    model_id = "global.anthropic.claude-sonnet-5-5"
    client = ComposeClient(
        [
            delta(0, text=compose_json(section())),
            {"messageStop": {"stopReason": "end_turn"}},
        ]
    )

    async def ignore(_):
        pass

    asyncio.run(
        StreamingClaudeAgentModel((model_id,), client).stream_compose(
            model_id, [], [compose_tool()], 4096, ignore, low_latency=True
        )
    )
    assert client.requests[0]["additionalModelRequestFields"] == (
        existing | {"thinking": {"type": "between_tools"}}
    )
    assert "thinking" not in existing


def test_low_latency_does_not_change_a_chosen_call_fallback():
    model_id = "global.anthropic.claude-sonnet-5-5"
    tool = compose_tool()
    tool["toolSpec"]["inputSchema"]["json"]["additionalProperties"] = True
    client = ComposeClient(
        [
            tool_start(),
            delta(0, toolUse={"input": compose_json(section())}),
            {"contentBlockStop": {"contentBlockIndex": 0}},
            {"messageStop": {"stopReason": "tool_use"}},
        ]
    )

    async def ignore(_):
        pass

    asyncio.run(
        StreamingClaudeAgentModel((model_id,), client).stream_compose(
            model_id, [], [tool], 4096, ignore, low_latency=True
        )
    )
    assert len(client.requests) == 1
    assert "toolConfig" in client.requests[0]
    assert "additionalModelRequestFields" not in client.requests[0]


def test_regular_research_stream_does_not_change_supported_model_thinking():
    model_id = "global.anthropic.claude-sonnet-5-5"
    client = ComposeClient(
        [
            delta(0, text="I will read the supplied evidence."),
            {"messageStop": {"stopReason": "end_turn"}},
        ]
    )

    async def ignore(_):
        pass

    tools = [
        {
            "toolSpec": {
                "name": "search_documents",
                "description": "Find supplied documentation",
                "inputSchema": {"json": {"type": "object", "properties": {}}},
            }
        }
    ]
    asyncio.run(
        StreamingClaudeAgentModel((model_id,), client).stream(model_id, [], tools, 2048, ignore)
    )
    assert len(client.requests) == 1
    assert client.requests[0]["additionalModelRequestFields"] == {
        "output_config": {"effort": "medium"}
    }


@pytest.mark.parametrize(
    ("model_id", "expected"),
    [
        ("anthropic.claude-sonnet-5-5", {"output_config": {"effort": "medium"}}),
        ("global.anthropic.claude-sonnet-5-5", {"output_config": {"effort": "medium"}}),
        ("apac.anthropic.claude-sonnet-5-5", {"output_config": {"effort": "medium"}}),
        ("global.anthropic.claude-sonnet-5", None),
        ("global.anthropic.claude-opus-5-5", None),
        ("global.anthropic.claude-haiku-5-5", None),
        ("global.anthropic.claude-sonnet-5-5:other-version", None),
    ],
)
def test_automatic_tool_requests_share_effort_in_streaming_and_complete_calls(model_id, expected):
    class Client:
        def __init__(self):
            self.requests = []

        def converse(self, **request):
            self.requests.append(request)
            return {"output": {"message": {"content": [{"text": "확인하겠습니다."}]}}, "usage": {}}

        def converse_stream(self, **request):
            self.requests.append(request)
            return {
                "stream": Source(
                    [
                        delta(0, text="확인하겠습니다."),
                        {"messageStop": {"stopReason": "end_turn"}},
                    ]
                )
            }

    client = Client()
    tools = [
        {
            "toolSpec": {
                "name": "search_documents",
                "description": "Find supplied documentation",
                "inputSchema": {"json": {"type": "object", "properties": {}}},
            }
        }
    ]
    history = [{"role": "user", "content": [{"text": "문서에서 조건을 찾아줘"}]}]
    emitted = []

    async def take(text):
        emitted.append(text)

    async def scenario():
        await (
            ClaudeAgentModel((model_id,), client)
            .with_language("ko")
            .complete(model_id, history, tools, 2048)
        )
        await (
            StreamingClaudeAgentModel((model_id,), client)
            .with_language("ko")
            .stream(model_id, history, tools, 2048, take)
        )

    asyncio.run(scenario())
    first, second = client.requests
    assert first == second
    assert first.get("additionalModelRequestFields") == expected
    assert first["toolConfig"]["toolChoice"] == {"auto": {}}
    assert first["toolConfig"]["tools"][:-1] == tools
    assert first["inferenceConfig"] == {"maxTokens": 2048}
    assert emitted == ["확인하겠습니다."]
    assert history == [{"role": "user", "content": [{"text": "문서에서 조건을 찾아줘"}]}]


@pytest.mark.parametrize(
    ("settings", "kept"),
    [
        ({"output_config": {"effort": "xhigh"}}, True),
        ({"output_config": {"effort": "max"}}, True),
        ({"thinking": {"type": "adaptive"}}, True),
        ({"output_config": {"effort": "high"}}, False),
    ],
)
def test_low_latency_is_not_sent_with_an_effort_or_thinking_it_cannot_take(
    monkeypatch, settings, kept
):
    """between_tools is refused above effort high and takes no other thinking field."""
    from adapters.models import agent_streaming

    prepare = agent_streaming.asked_as

    def prepared_with_settings(request, spec):
        return prepare(request, spec) | {"additionalModelRequestFields": dict(settings)}

    monkeypatch.setattr(agent_streaming, "asked_as", prepared_with_settings)
    model_id = "global.anthropic.claude-sonnet-5-5"
    client = ComposeClient(
        [
            delta(0, text=compose_json(section())),
            {"messageStop": {"stopReason": "end_turn"}},
        ]
    )

    async def ignore(_):
        pass

    asyncio.run(
        StreamingClaudeAgentModel((model_id,), client).stream_compose(
            model_id, [], [compose_tool()], 4096, ignore, low_latency=True
        )
    )
    sent = client.requests[0]["additionalModelRequestFields"]
    assert sent == (settings if kept else settings | {"thinking": {"type": "between_tools"}})


def test_the_final_compose_writes_no_cache_point_after_its_last_message():
    """Nothing reads the compose transcript as a prefix: its write would be paid for
    nothing. The system prompt's point stays (other turns' composes read it)."""
    model_id = "global.anthropic.claude-sonnet-5-5"
    client = ComposeClient(
        [
            delta(0, text=compose_json(section())),
            {"messageStop": {"stopReason": "end_turn"}},
        ]
    )

    async def ignore(_):
        pass

    messages = [{"role": "user", "content": [{"text": "q"}]}]
    asyncio.run(
        StreamingClaudeAgentModel((model_id,), client).stream_compose(
            model_id, messages, [compose_tool()], 4096, ignore
        )
    )
    request = client.requests[0]
    assert all("cachePoint" not in b for m in request["messages"] for b in m["content"])
    assert request["system"][-1] == {"cachePoint": {"type": "default"}}
