"""A streamed composition whose section its schema refuses is sent back to the model as
compose_answer's tool error, as the answer composed unstreamed is (mcp_contract.agent:
answer_grounding.resolve), and the model writes it again: the turn is not ended for it.
Through the host's own streaming parser (StreamingClaudeAgentModel.stream_compose over a
provider stream): its refusal of a section ("Invalid composed answer section.") ended the
turn (agent_loop._run, agent.turn_failed) where the same answer unstreamed was a tool error
the model wrote again from."""

import json

import pytest

from adapters.models.agent_streaming import StreamingClaudeAgentModel
from packages.apps.answerer.tests.test_agent import Model, create, run, tool, tool_results
from packages.apps.answerer.tests.test_document_streaming import snapshots
from packages.apps.answerer.tests.test_source_answer_continuity import document, project

PRICE = "The published price is 10 USD."


def composition(*sections):
    return json.dumps({"sections": list(sections)}, ensure_ascii=False)


class Provider:
    """ConverseStream answering each composition in turn, its text as structured output
    writes it (one text block)."""

    def __init__(self, compositions):
        self.compositions = list(compositions)
        self.requests = []

    def converse_stream(self, **request):
        self.requests.append(request)
        written = self.compositions.pop(0)

        def events():
            for start in range(0, len(written), 500):
                piece = written[start : start + 500]
                yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": piece}}}
            yield {"contentBlockStop": {"contentBlockIndex": 0}}
            yield {"messageStop": {"stopReason": "end_turn"}}
            yield {"metadata": {"usage": {"inputTokens": 10, "outputTokens": 20}}}

        return {"stream": events()}


class Writer(Model):
    """Reads the document and begins its answer, twice if told to write it again; each
    composition is the provider's next, read by the host's streaming parser."""

    def __init__(self, document_id, *compositions):
        super().__init__(
            tool(
                "get_document_evidence",
                {"document_id": document_id, "segment_index": 0},
                "read-source",
            ),
            tool("begin_answer", {}, "begin-source-answer"),
            tool("begin_answer", {}, "begin-source-answer-again"),
        )
        self.provider = Provider(compositions)

    async def stream_compose(
        self, model_id, messages, tools, output_tokens, on_section, *, low_latency=False
    ):
        streaming = StreamingClaudeAgentModel((model_id,), self.provider)
        return await streaming.stream_compose(
            model_id, messages, tools, output_tokens, on_section, low_latency=low_latency
        )


@pytest.mark.parametrize(
    "refused",
    [
        {"text": "x" * 6001, "references": ["price"]},
        {"text": "", "references": ["price"]},
        {"text": PRICE, "references": [f"price-{i}" for i in range(21)]},
        {"text": PRICE, "references": ["price"], "confidence": "high"},
    ],
    ids=["text-past-6000", "text-empty", "references-past-20", "key-not-in-the-schema"],
)
def test_a_section_its_schema_refuses_is_written_again_not_the_end_of_the_turn(
    app, client, as_user, refused
):
    p = project(app, client, as_user)
    doc = document(app, p)
    receipt = create(client, as_user, p, question="What is the published price?")
    written_again = composition({"text": PRICE, "references": [doc.id]})
    model = Writer(doc.id, composition(refused), written_again)
    events = run(app, model, p, receipt["turn"]["id"])
    ended = snapshots(events)[-1]
    assert ended["status"] == "completed", ended.get("error")
    assert [s["text"] for s in ended["published_sections"]] == [PRICE]
    assert PRICE in events[-2]["question"]["answer"]["message"]
    # Told, as compose_answer's tool error its arguments' schema gives the answer composed
    # unstreamed (mcp_contract.agent), and asked once again: two compositions.
    (told,) = [r for r in tool_results(model.requests) if r.get("tool_error")]
    assert told["message"] == "도구 이름 또는 인자가 허용되지 않습니다."
    assert len(model.provider.requests) == 2
    # What it refused was never shown.
    shown = json.dumps(snapshots(events), ensure_ascii=False)
    assert "x" * 100 not in shown and "confidence" not in shown


def test_a_section_published_before_the_refused_one_stands_and_is_written_again_first(
    app, client, as_user
):
    p = project(app, client, as_user)
    doc = document(app, p)
    receipt = create(client, as_user, p, question="What is the published price?")
    first = {"text": PRICE, "references": [doc.id]}
    then = "This amount comes from the supplied price document."
    model = Writer(
        doc.id,
        composition(first, {"text": then + " " + "x" * 6001, "references": [doc.id]}),
        composition(first, {"text": then, "references": [doc.id]}),
    )
    events = run(app, model, p, receipt["turn"]["id"])
    ended = snapshots(events)[-1]
    assert ended["status"] == "completed", ended.get("error")
    assert [s["text"] for s in ended["published_sections"]] == [PRICE, then]
    # The section shown before the refused one stood while the answer was written again:
    # the writer was told it was delivered, to write it first as it was.
    again = json.dumps(model.provider.requests[1], ensure_ascii=False)
    assert "already delivered" in again and PRICE in again
    assert "x" * 100 not in json.dumps(snapshots(events))
