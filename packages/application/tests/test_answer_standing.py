"""A composed answer refused for what its sections cite is written again at once, told every
section that is wrong; the turn's last response is kept for it; refused twice, what stands of
it is the answer. A result of an earlier turn that was given with the conversation is cited
like one of this turn's. Synthetic tools and a scripted model."""

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_agent_context import loop_for, tool_use

from application.questions.agent_loop import GATHERED_NOTES, REFUSED_AT_MOST, ModelReply
from application.questions.agent_models import AgentLimits
from application.questions.agent_words import untrusted
from application.questions.answer_grounding import (
    earlier_read,
    left_to_read,
    references,
    rendered,
    resolve,
    standing,
)

LIMITS = AgentLimits(context_bytes=160_000, model_calls=8, tool_calls=12)
ORDERS = {"columns": ["store", "orders"], "rows": [["Harbor", "3"], ["Mill", "9"]]}
RETURNS = {"columns": ["reason", "returns"], "rows": [["Damaged", "4"]]}


def section(text, *cites):
    return {"text": text, "references": list(cites)}


GUIDE = section("The guide counts an order once it is paid.", "guide")
COUNTED = section("Mill has 9 orders and Harbor 3.", "part-1")
MIXED = section("Returned orders stay counted, as the guide says.", "part-2", "guide")
MADE_UP = section("Damaged goods: 4 returns.", "question-20260101-part-id-placeholder")


class Writer:
    """Answers with each of `responses` in turn, whatever it is asked; keeps what it was
    made to call and what it was given last."""

    def __init__(self, *responses):
        self.responses, self.forced, self.given = list(responses), [], []

    async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
        self.forced.append(forced)
        self.given.append(json.dumps(messages[-1]["content"], ensure_ascii=False))
        name, arguments = self.responses.pop(0)
        return ModelReply(content=[tool_use(name, f"{name}-{len(self.forced)}", arguments)])


def composed(*sections):
    return "compose_answer", {"sections": list(sections)}


SEARCH, ASK, BEGIN = ("search_documents", {}), ("ask", {"question": "q"}), ("begin_answer", {})


def turn_of(model, limits=LIMITS):
    """A turn over one guide and a data question answered in two parts."""
    loop, turn = loop_for(model, limits)

    async def schemas():
        names = ("search_documents", "ask", "compose_answer", "begin_answer")
        return [{"toolSpec": {"name": n, "inputSchema": {"json": {}}}} for n in names]

    async def execute(turn, call):
        if call.name == "compose_answer":
            try:
                sections = resolve(turn, call.arguments)
            except ValueError as error:
                return {"tool_error": True, "message": str(error)}
            said = [s.model_dump(mode="json") for s in sections]
            return {"status": "grounded_answer", "sections": said, "message": rendered(sections)}
        if call.name == "begin_answer":
            return {"status": "begin_answer", "message": "Write the final cited answer now."}
        if call.name == "search_documents":
            turn.source_revisions["guide"] = {"analysis_version": 1}
            return {"matches": [{"document_id": "guide"}], "beside": ["the-other-guide"]}
        turn.question_ids += ["part-1", "part-2"]
        parts = [
            {"question_id": f"part-{n}", "status": "answered", **answer}
            for n, answer in ((1, ORDERS), (2, RETURNS))
        ]
        return {"question_id": call.question_id, "status": "split", "part_results": parts}

    loop.tools = SimpleNamespace(schemas=schemas, execute=execute)
    return loop, turn


def run(model, limits=LIMITS):
    loop, turn = turn_of(model, limits)
    asyncio.run(loop._run(turn))
    assert turn.status == "completed", turn.error
    return turn


def test_a_refused_answer_is_written_again_at_once_told_every_section_that_is_wrong():
    good = composed(GUIDE, COUNTED, section("Damaged goods: 4 returns.", "part-2"))
    model = Writer(SEARCH, ASK, BEGIN, composed(MIXED, COUNTED, MADE_UP), good)
    turn = run(model)
    # The one after the refusal is made to compose: it had only asked to begin again.
    assert model.forced == [None, None, None, "compose_answer", "compose_answer"]
    told = model.given[-1]
    assert "section 1 cites part-2 (calculation), guide (source)" in told
    assert f"section 3 cites {MADE_UP['references'][0]}" in told and "section 2" not in told
    assert [s["kinds"] for s in turn.answer_sections] == [
        ["source"],
        ["calculation"],
        ["calculation"],
    ]
    assert GATHERED_NOTES["basis"]["ko"] not in turn.text


def test_an_answer_refused_twice_is_what_stands_of_it_and_the_results_it_leaves_out():
    model = Writer(
        SEARCH, ASK, BEGIN, composed(MIXED), composed(GUIDE, COUNTED, MIXED, MADE_UP), None
    )
    turn = run(model)
    assert model.forced.count("compose_answer") == REFUSED_AT_MOST and model.responses == [None]
    assert [(s["kinds"], [r["id"] for r in s["references"]]) for s in turn.answer_sections] == [
        (["source"], ["guide"]),
        (["calculation"], ["part-1"]),
        # No section left cites it: said as it came, never lost with the words refused.
        (["calculation"], ["part-2"]),
    ]
    assert "- reason: Damaged, returns: 4" in turn.text
    assert turn.text.endswith(GATHERED_NOTES["basis"]["ko"])
    # What was refused is not shown, whatever it says.
    assert MIXED["text"] not in turn.text and MADE_UP["text"] not in turn.text


def test_nothing_that_stands_is_written_again_while_there_is_a_response_left():
    third = composed(GUIDE, COUNTED)
    model = Writer(SEARCH, ASK, BEGIN, composed(MIXED), composed(MADE_UP), third)
    turn = run(model)
    assert model.forced[3:] == ["compose_answer"] * 3
    assert turn.text == rendered(resolve(turn, third[1]))


def test_an_answer_refused_with_the_last_response_is_what_stands_of_it():
    model = Writer(SEARCH, ASK, BEGIN, composed(GUIDE, MIXED))
    turn = run(model, LIMITS.model_copy(update={"model_calls": 4}))
    assert model.forced == [None, None, None, "compose_answer"]
    assert GUIDE["text"] in turn.text and "- store: Mill, orders: 9" in turn.text
    assert "작업 한도" not in turn.text and turn.text.endswith(GATHERED_NOTES["basis"]["ko"])


def test_what_a_refused_answer_has_yet_to_read_is_read_before_it_is_written_again():
    unread = composed(GUIDE, section("The other guide says more.", "the-other-guide"))
    model = Writer(SEARCH, ASK, BEGIN, unread, SEARCH, BEGIN, composed(GUIDE, COUNTED))
    turn = run(model)
    # Named in what it was given: the response after the refusal may read it.
    assert model.forced == [*[None] * 3, "compose_answer", None, None, "compose_answer"]
    assert GUIDE["text"] in turn.text


def test_the_last_response_of_a_turn_that_read_documents_is_its_composition():
    """Its data question asked at the wrap-up, the turn began its answer with the last
    response it had, and none was left to write it."""
    model = Writer(SEARCH, ASK, composed(GUIDE, COUNTED))
    turn = run(model, LIMITS.model_copy(update={"model_calls": 3}))
    assert model.forced == [None, None, "compose_answer"]
    assert turn.model_calls == 3 and GUIDE["text"] in turn.text


def test_an_answer_whose_shape_is_refused_leaves_the_results_as_before():
    model = Writer(SEARCH, ASK, BEGIN, composed(section("", "guide")))
    turn = run(model, LIMITS.model_copy(update={"model_calls": 4}))
    assert "- store: Mill, orders: 9" in turn.text and "작업 한도" in turn.text
    assert turn.answer_sections == []


def follow_up(*results, **versions):
    """A turn given `results` with the conversation before its question."""
    before = [{"question": "Orders?", "answer": "Mill has 9.", "results": list(results)}]
    return SimpleNamespace(
        graph_references={},
        source_revisions={},
        calls=[],
        question_ids=[],
        knowledge_version=7,
        earlier_results=versions,
        messages=[
            {
                "role": "user",
                "content": [
                    {"text": "Calendar reference day: 2026-12-31."},
                    {"text": untrusted({"earlier_conversation": before})},
                    {"text": "Which was it?"},
                ],
            }
        ],
    )


def test_a_result_given_with_the_conversation_is_cited_as_it_was_computed():
    given = {"question_id": "orders", "total_rows": 2, **ORDERS}
    turn = follow_up(given, orders=5, elsewhere=5)
    assert earlier_read(turn) == {"orders": 5}
    (said,) = resolve(turn, {"sections": [section("Mill has 9.", "orders")]})
    assert said.kinds == ["calculation"] and said.references[0]["knowledge_version"] == 5
    # What the turn itself read has none: a section of documents is shown as it is written.
    assert references(turn, earlier=False) == {}
    with pytest.raises(ValueError, match="section 1 cites elsewhere"):
        resolve(turn, {"sections": [section("Mill has 9.", "elsewhere")]})


@pytest.mark.parametrize(
    ("given", "read"),
    [
        ({"question_id": "orders"}, False),  # no room for more than its ID
        ({"question_id": "orders", "definitions_changed_since": True}, False),
        ({"question_id": "orders", "column_extremes": []}, True),  # its facts alone
        ({"question_id": "orders", "definitions_changed_since": True, **ORDERS}, True),
    ],
)
def test_a_result_given_by_its_id_alone_is_not_read(given, read):
    assert bool(earlier_read(follow_up(given, orders=5))) == read


def test_a_turn_of_another_shape_has_read_no_earlier_result():
    turn = SimpleNamespace(graph_references={}, source_revisions={}, calls=[])
    assert earlier_read(turn) == {} and references(turn) == {}


def test_every_wrong_section_is_said_with_what_it_cites():
    turn = follow_up({"question_id": "orders", **ORDERS}, orders=5)
    turn.source_revisions["guide"] = {"analysis_version": 1}
    both = section("As the guide says, 9.", "orders", "guide", "made-up", "orders")
    kept, wrong = standing(turn, {"sections": [GUIDE, both, section("9.", "orders"), MADE_UP]})
    assert [s.text for s in kept] == [GUIDE["text"], "9."]
    unread, mixed = wrong
    assert unread.endswith(f"section 2 cites made-up; section 4 cites {MADE_UP['references'][0]}")
    assert mixed.endswith("section 2 cites orders (calculation), guide (source)")
    with pytest.raises(ValueError, match=r"^Read the evidence .*Separate source claims"):
        resolve(turn, {"sections": [GUIDE, both]})


def test_only_what_the_turn_was_told_of_is_left_to_read():
    turn = follow_up({"question_id": "orders"}, orders=5)
    listed = {"sections": [section("Mill has 9.", "orders")]}
    assert left_to_read(turn, listed)  # given by its ID alone: get_question reads it
    made_up = {"sections": [MADE_UP]}
    assert not left_to_read(turn, made_up)
    # The refusal said back to it names what it made up: that is not where it could be read.
    try:
        resolve(turn, made_up)
    except ValueError as error:
        block = {"text": untrusted({"tool_error": True, "message": str(error)})}
    turn.messages.append({"role": "user", "content": [{"toolResult": {"content": [block]}}]})
    assert not left_to_read(turn, made_up) and left_to_read(turn, listed)
    assert not left_to_read(turn, {"sections": []})
