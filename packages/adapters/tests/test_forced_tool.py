"""A forced tool call asked as the 5.5 models take it (adapters.models.forced_tool)."""

import copy
import json

import pytest

from adapters.models.forced_tool import (
    ForcedToolAsOutput,
    NoStrictForm,
    as_tool_use,
    asked_as,
    fits,
    strict_schema,
)
from core.analysis import interpret
from core.documents import extract, pages
from core.knowledge import translate
from core.query import direct, intent, review, sparql


def test_every_object_is_closed_defs_included():
    schema = {
        "type": "object",
        "properties": {"a": {"$ref": "#/$defs/A"}, "b": {"properties": {"c": {"type": "string"}}}},
        "$defs": {"A": {"type": "object", "properties": {"x": {"type": "integer"}}}},
    }
    strict = strict_schema(schema)
    assert strict["additionalProperties"] is False
    assert strict["$defs"]["A"]["additionalProperties"] is False
    assert strict["properties"]["b"]["additionalProperties"] is False
    assert "additionalProperties" not in schema  # a new schema: the given one is as it was


def test_refused_constraints_are_taken_out_and_said_in_the_description():
    schema = {
        "type": "object",
        "properties": {
            "steps": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 5},
            "one": {"type": "array", "items": {"type": "string"}, "minItems": 1},
            "score": {"type": "number", "minimum": 0, "maximum": 1, "description": "0..1"},
            "reason": {"type": "string", "minLength": 1, "maxLength": 1500},
            "day": {"type": "string", "format": "date"},
            "code": {"type": "string", "format": "iso-3166"},
            "word": {"type": "string", "pattern": "^[a-z]+$", "default": "x", "title": "W"},
        },
    }
    p = strict_schema(schema)["properties"]
    assert p["steps"] == {
        "type": "array",
        "items": {"type": "string"},
        "description": "(maxItems: 5; minItems: 2)",
    }
    assert p["one"]["minItems"] == 1  # 0 and 1 are taken
    assert p["score"] == {"type": "number", "description": "0..1 (minimum: 0; maximum: 1)"}
    assert p["reason"]["description"] == "(minLength: 1; maxLength: 1500)"
    assert p["day"]["format"] == "date"
    assert "format" not in p["code"] and p["code"]["description"] == "(format: iso-3166)"
    # Taken as they are (Haiku 5.5): a pattern, a default, a title.
    assert p["word"] == schema["properties"]["word"]


def test_a_property_with_a_default_is_required_in_the_order_named():
    """Structured output writes required properties first: a reason named before its
    verdict (sparql.SparqlAnswer) is written first only when it is required too."""
    schema = {
        "type": "object",
        "properties": {
            "reason": {"type": "string", "default": ""},
            "answerable": {"type": "boolean"},
            "sparql": {"type": "string", "default": ""},
            "note": {"type": "string"},
        },
        "required": ["answerable"],
    }
    assert strict_schema(schema)["required"] == ["reason", "answerable", "sparql"]
    actual = strict_schema(tool(sparql)["inputSchema"]["json"])
    # What the question asks the result to show is written before the SPARQL showing it
    # (core.query.asked_outputs).
    assert actual["required"] == [
        "reason",
        "answerable",
        "outputs",
        # The question's words narrowing its rows, before the SPARQL keeping them
        # (core.query.restricting_words; 2026-12-05).
        "restricting",
        "sparql",
        # What the reader calls each column of it, once it is written (core.query.headings).
        "headings",
        "undefined",
        "time_axis",
        # What the reason claims, quoted (core/query/said.py): last, after the verdict.
        "said",
    ]
    # Required structured output must still express "no host time window".
    assert actual["properties"]["time_axis"]["anyOf"] == [
        {"type": "string"},
        {"type": "null"},
    ]


def test_one_of_is_any_of_and_a_discriminator_is_dropped():
    schema = {
        "oneOf": [{"$ref": "#/$defs/A"}, {"$ref": "#/$defs/B"}],
        "discriminator": {"propertyName": "kind"},
    }
    assert strict_schema(schema) == {"anyOf": [{"$ref": "#/$defs/A"}, {"$ref": "#/$defs/B"}]}


def test_a_map_of_enum_keys_is_an_object_of_those_keys_and_one_of_free_keys_has_no_form():
    words = {"type": "object", "properties": {"label": {"type": "string"}}}
    keyed = {
        "type": "object",
        "additionalProperties": words,
        "propertyNames": {"enum": ["ko", "en"]},
    }
    strict = strict_schema(keyed)
    assert strict["additionalProperties"] is False and "propertyNames" not in strict
    assert set(strict["properties"]) == {"ko", "en"} and "required" not in strict
    assert strict["properties"]["ko"]["additionalProperties"] is False
    with pytest.raises(NoStrictForm):
        strict_schema({"type": "object", "additionalProperties": words})


def tool(module):
    return module.tool_spec()["toolSpec"]


def test_the_paths_schemas_are_asked_as_structured_output_but_record_query():
    """record_query's QuerySpec is past structured output's limits (fits); the others are
    within them, so a change that takes one past them is seen here, not at the model."""
    for spec in (
        tool(sparql),
        tool(direct),
        tool(translate),
        tool(pages),
        tool(extract),
        interpret.tool_spec()["toolSpec"],
        review._tool()["toolSpec"],
    ):
        assert fits(strict_schema(spec["inputSchema"]["json"])), spec["name"]
    assert not fits(strict_schema(tool(intent)["inputSchema"]["json"]))


def request(spec, messages=None):
    return {
        "modelId": "global.anthropic.claude-sonnet-5-5",
        "system": [{"text": "rules"}, {"cachePoint": {"type": "default"}}],
        "messages": messages or [{"role": "user", "content": [{"text": "q"}]}],
        "toolConfig": {
            "tools": [{"toolSpec": spec}],
            "toolChoice": {"tool": {"name": spec["name"]}},
        },
        "inferenceConfig": {"maxTokens": 100},
    }


SQL = tool(direct)


def test_a_forced_call_within_the_limits_is_asked_as_structured_output():
    sent = request(SQL)
    before = copy.deepcopy(sent)
    asked = asked_as(sent, SQL)
    assert sent == before
    assert "toolConfig" not in asked
    assert asked["system"] == sent["system"]  # its cache point where it was
    definition = asked["outputConfig"]["textFormat"]["structure"]["jsonSchema"]
    assert asked["outputConfig"]["textFormat"]["type"] == "json_schema"
    assert definition["name"] == "record_sql" and definition["description"] == SQL["description"]
    assert json.loads(definition["schema"]) == strict_schema(SQL["inputSchema"]["json"])


def test_a_call_and_its_result_sent_back_are_told_as_text_without_tools():
    messages = [
        {"role": "user", "content": [{"text": "q"}]},
        {
            "role": "assistant",
            "content": [
                {"toolUse": {"toolUseId": "t", "name": "record_sql", "input": {"sql": "SELECT 1"}}}
            ],
        },
        {
            "role": "user",
            "content": [
                {"toolResult": {"toolUseId": "t", "content": [{"text": "틀림"}], "status": "error"}}
            ],
        },
    ]
    asked = asked_as(request(SQL, messages), SQL)
    assert asked["messages"][1]["content"] == [{"text": '{"sql": "SELECT 1"}'}]
    assert asked["messages"][2]["content"] == [{"text": "틀림"}]
    assert messages[1]["content"][0]["toolUse"]["input"] == {"sql": "SELECT 1"}


def test_a_forced_call_past_the_limits_is_left_to_the_model_and_told():
    spec = tool(intent)
    sent = request(spec)
    asked = asked_as(sent, spec)
    assert asked["toolConfig"] == {"tools": sent["toolConfig"]["tools"], "toolChoice": {"auto": {}}}
    assert asked["system"][:2] == sent["system"]  # cached as before; the rule after it
    assert "`record_query` tool exactly once" in asked["system"][2]["text"]
    assert asked["messages"] == sent["messages"]
    assert "outputConfig" not in asked


def answered(*blocks, stop="end_turn"):
    return {
        "output": {"message": {"role": "assistant", "content": list(blocks)}},
        "stopReason": stop,
        "usage": {"inputTokens": 3},
    }


def test_the_structured_answer_is_read_back_as_the_call():
    thought = {"reasoningContent": {"reasoningText": {"text": ""}}}
    got = as_tool_use(answered(thought, {"text": '{"sql": "SELECT 1"}'}), "record_sql")
    assert got["stopReason"] == "tool_use" and got["usage"] == {"inputTokens": 3}
    assert got["output"]["message"]["content"] == [
        thought,
        {
            "toolUse": {
                "toolUseId": "tooluse_record_sql",
                "name": "record_sql",
                "input": {"sql": "SELECT 1"},
            }
        },
    ]


def test_an_answer_that_is_no_json_object_is_left_as_written():
    for text, stop in (('{"sql": "SEL', "max_tokens"), ("Sorry.", "end_turn"), ("[1]", "end_turn")):
        response = answered({"text": text}, stop=stop)
        assert as_tool_use(response, "record_sql") is response


def test_a_structured_answer_cut_at_max_tokens_says_so_through_the_client():
    """Cut is not prose: the caller reads no call and the stopReason it was cut with, so a
    path can split what it asked (extract.extract_split) instead of failing it."""
    cut = answered(
        {"text": '{"summary": "운영 정책과 용어", "entities": [{"ref": "e1'}, stop="max_tokens"
    )
    got = ForcedToolAsOutput(Recorded(cut)).converse(**request(SQL))
    assert got["stopReason"] == "max_tokens"
    assert not any("toolUse" in b for b in got["output"]["message"]["content"])
    prose = ForcedToolAsOutput(Recorded(answered({"text": "Sorry."}))).converse(**request(SQL))
    assert prose["stopReason"] == "end_turn"


def test_a_cut_answer_is_said_by_its_tool_and_model(capsys, caplog):
    """A path whose budget the model's reasoning ate reads no call and falls back quietly:
    the cut is said, as a log line and as the ModelCuts metric, by tool and model."""
    cut = answered({"text": '{"tables": ["a.b'}, stop="max_tokens") | {
        "usage": {"outputTokens": 100}
    }
    ForcedToolAsOutput(Recorded(cut)).converse(**request(SQL))
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["ModelCuts"] == 1 and line["Tool"] == SQL["name"]
    assert line["Model"] == "global.anthropic.claude-sonnet-5-5"
    assert line["_aws"]["CloudWatchMetrics"][0]["Dimensions"] == [["Tool", "Model"], []]
    assert f"model.cut tool={SQL['name']}" in caplog.text and "max_tokens=100" in caplog.text
    # Answered whole, nothing is said.
    ForcedToolAsOutput(Recorded(answered({"text": '{"sql": "SELECT 1"}'}))).converse(**request(SQL))
    assert "ModelCuts" not in capsys.readouterr().out


def test_a_call_the_model_made_is_read_as_it_is():
    response = answered(
        {"text": "ok"},
        {"toolUse": {"toolUseId": "x", "name": "record_query", "input": {}}},
        stop="tool_use",
    )
    assert as_tool_use(response, "record_query") is response


class Recorded:
    def __init__(self, response):
        self.response, self.sent = response, []
        self.meta = "meta"

    def converse(self, **request):
        self.sent.append(request)
        return self.response


def test_the_client_asks_only_a_forced_call_otherwise():
    inner = Recorded(answered({"text": '{"sql": "SELECT 1", "answerable": true}'}))
    client = ForcedToolAsOutput(inner)
    got = client.converse(**request(SQL))
    assert "outputConfig" in inner.sent[0]
    assert got["output"]["message"]["content"][0]["toolUse"]["input"]["sql"] == "SELECT 1"
    plain = {"modelId": "m", "messages": [{"role": "user", "content": [{"text": "q"}]}]}
    assert client.converse(**plain) is inner.response and inner.sent[1] == plain
    chosen = request(SQL) | {
        "toolConfig": {"tools": [{"toolSpec": SQL}], "toolChoice": {"auto": {}}}
    }
    client.converse(**chosen)
    assert inner.sent[2] == chosen
    assert client.meta == "meta"  # the rest of the client as it is


def test_a_grammar_bedrock_refuses_is_asked_again_as_a_chosen_call_and_from_then_on():
    """2026-12-01: record_definition read with a concept's name is within fits' limits, but
    Bedrock refused its grammar as too large; every draft of a concept was a 500."""
    from botocore.exceptions import ClientError

    from adapters.models import forced_tool
    from core.knowledge.definition_structure import tool_spec

    spec = tool_spec(named=True)["toolSpec"]
    called = {"toolUse": {"toolUseId": "t", "name": spec["name"], "input": {"mapped": False}}}

    class Refusing(Recorded):
        def converse(self, **request):
            self.sent.append(request)
            if "outputConfig" in request:
                raise ClientError(
                    {
                        "Error": {
                            "Code": "ValidationException",
                            "Message": "The compiled "
                            "grammar is too large, which would cause performance issues.",
                        }
                    },
                    "Converse",
                )
            return self.response

    forced_tool._GRAMMAR_REFUSED.clear()
    inner = Refusing(answered(called))
    client = ForcedToolAsOutput(inner)
    got = client.converse(**request(spec))
    assert got["output"]["message"]["content"][0]["toolUse"]["input"] == {"mapped": False}
    first, again = inner.sent
    assert "outputConfig" in first and again["toolConfig"]["toolChoice"] == {"auto": {}}
    # The next is asked as a chosen call at once; another refusal is not taken for this one.
    client.converse(**request(spec))
    assert len(inner.sent) == 3 and "outputConfig" not in inner.sent[2]
    forced_tool._GRAMMAR_REFUSED.clear()

    class Other(Recorded):
        def converse(self, **request):
            raise ClientError({"Error": {"Code": "ValidationException", "Message": "x"}}, "C")

    with pytest.raises(ClientError):
        ForcedToolAsOutput(Other(None)).converse(**request(spec))
