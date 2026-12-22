"""A query's writer told to call its tool, not forced to (core.query.chosen_call): asked lean
only, its answer read as a forced one's, and asked again forced when it is in no form."""

import json

import pytest
from test_explore import SNAPSHOT, TODAY

from core.query import direct, sparql
from core.query.chosen_call import one_call, told_to_call
from core.query.execution_trace import Trace, tracing

TOOL = {
    "toolSpec": {
        "name": "record_query",
        "description": "Record the query.",
        "inputSchema": {"json": {"type": "object", "properties": {"query": {"type": "string"}}}},
    }
}
REQUEST = {
    "modelId": "m",
    "system": [{"text": "rules"}, {"cachePoint": {"type": "default"}}, {"text": "today"}],
    "messages": [{"role": "user", "content": [{"text": "q"}]}],
    "inferenceConfig": {"maxTokens": 8_000},
}


def call(name="record_query", **given):
    return {"toolUse": {"toolUseId": "t1", "name": name, "input": given}}


def answer(*blocks, stop="tool_use", output=10):
    return {
        "output": {"message": {"role": "assistant", "content": list(blocks)}},
        "stopReason": stop,
        "usage": {"inputTokens": 100, "outputTokens": output},
    }


class Model:
    """Gives each reply in turn, the last again past them."""

    def __init__(self, *replies):
        self.replies, self.sent = list(replies), []

    def converse(self, **request):
        self.sent.append(json.loads(json.dumps(request)))
        return self.replies[min(len(self.sent), len(self.replies)) - 1]


def asked(model, *, told=True):
    return one_call(
        model.converse,
        REQUEST,
        TOOL,
        told=told,
        holds=lambda given: isinstance(given["query"], str),
    )


def forced(request):
    return request["toolConfig"]["toolChoice"] == {"tool": {"name": "record_query"}}


def test_told_to_call_the_request_is_the_forced_one_and_a_last_line():
    """What is cached before the question stays what it was: the tools, then the system."""
    model = Model(answer(call(query="SELECT 1")))
    asked(model)
    asked(model, told=False)
    told, as_it_was = model.sent
    assert forced(as_it_was) and as_it_was["system"] == REQUEST["system"]
    assert told["toolConfig"] == as_it_was["toolConfig"] | {"toolChoice": {"auto": {}}}
    *before, last = told["system"]
    assert before == REQUEST["system"] and "`record_query`" in last["text"]
    assert told["messages"] == as_it_was["messages"]


@pytest.mark.parametrize(
    "first",
    [
        answer({"text": "The query is SELECT 1."}, stop="end_turn"),
        answer(call(query=["SELECT 1"])),
        answer({"text": '{"query": '}, stop="malformed_tool_use"),
    ],
    ids=["no call", "not in form", "broken"],
)
def test_an_answer_in_no_form_is_asked_for_again_forced(first):
    model = Model(first, answer(call(query="SELECT 1"), output=7))
    trace = Trace({})
    with tracing(trace):
        got, spent = asked(model)
    assert [forced(r) for r in model.sent] == [False, True]
    assert got["output"]["message"]["content"] == [call(query="SELECT 1")]
    assert (spent["input"], spent["output"]) == (200, 17)  # both askings are billed
    assert [s["kind"] for s in trace.spans] == ["writer.asked_again"]


@pytest.mark.parametrize("stop", ["max_tokens", "refusal", "model_context_window_exceeded"])
def test_an_answer_another_asking_would_end_as_well_is_not_asked_for_again(stop):
    model = Model(answer({"text": "SELECT"}, stop=stop))
    got, spent = asked(model)
    assert len(model.sent) == 1 and got["stopReason"] == stop and spent["output"] == 10


def test_forced_it_is_asked_once_whatever_it_answers():
    model = Model(answer({"text": "no call"}, stop="end_turn"))
    asked(model, told=False)
    assert [forced(r) for r in model.sent] == [True]


def test_told_to_call_changes_nothing_of_the_request_it_is_given():
    request = REQUEST | {"toolConfig": {"tools": [TOOL]}}
    before = json.dumps(request)
    told_to_call(request, "record_query")
    assert json.dumps(request) == before


SAID = {"answerable": False, "reason": "순서대로 고를 수 없음"}


@pytest.mark.parametrize("lean", [False, True])
def test_the_sparql_writer_is_told_to_call_only_when_lean(lean):
    model = Model(answer(call("record_sparql", **SAID)))
    got, _ = sparql.to_sparql("q", SNAPSHOT, model, "m", TODAY, lean=lean)
    assert ("auto" in model.sent[0]["toolConfig"]["toolChoice"]) is lean
    assert (len(model.sent), got.reason) == (1, SAID["reason"])


def test_a_list_the_sparql_writer_wrote_as_text_is_read_as_the_list():
    """Held to no schema a model may write a list as the JSON text of one."""
    outputs = [{"asked": "users", "column": "n"}]
    said = SAID | {"outputs": json.dumps(outputs)}
    model = Model(answer(call("record_sparql", **said)))
    got, _ = sparql.to_sparql("q", SNAPSHOT, model, "m", TODAY, lean=True)
    assert len(model.sent) == 1 and [o.asked for o in got.outputs] == ["users"]


def test_the_sparql_writer_s_answer_in_no_form_is_asked_for_again_forced():
    broken, whole = call("record_sparql", reason="?"), call("record_sparql", **SAID)
    model = Model(answer(broken), answer(whole))
    got, tokens = sparql.to_sparql("q", SNAPSHOT, model, "m", TODAY, lean=True)
    assert [list(r["toolConfig"]["toolChoice"]) for r in model.sent] == [["auto"], ["tool"]]
    assert (got.reason, tokens["output"]) == (SAID["reason"], 20)


@pytest.mark.parametrize("lean", [False, True])
def test_the_sql_writer_is_told_to_call_only_when_lean(lean):
    model = Model(answer(call("record_sql", answerable=False, reason="없음")))
    direct.write_sql("q", SNAPSHOT, model, "m", TODAY, lean=lean)
    assert ("auto" in model.sent[0]["toolConfig"]["toolChoice"]) is lean
    assert len(model.sent) == 1


def test_the_sql_writer_that_never_answers_says_what_both_askings_spent():
    model = Model(answer({"text": "…"}, stop="end_turn"))
    with pytest.raises(direct.DirectError) as failed:
        direct.write_sql("q", SNAPSHOT, model, "m", TODAY, lean=True)
    assert (failed.value.code, failed.value.tokens["output"]) == ("direct.no_call", 20)
