"""A query asked for as a tool call the model is told to make, not one it is forced to.

A path asks for one tool call and reads its input. The models that refuse a forced call are
sent it as structured output (adapters.models.forced_tool), whose text is held to the
schema as it is written. For an answer as long as a query that holding takes time: of the
same 24 recorded requests a SPARQL writer's took 27.7 s so and 18.7 s told to call its tool,
22 of them faster. A short judgement gains nothing by it (2.3 s, and 3.0 told).

What is written so is held to no schema, so an answer that called nothing, or not in the
tool's form, is asked for once more the forced way."""

from collections.abc import Callable
from typing import Any

from core.bedrock import tokens_of
from core.prompts import text
from core.query.call_ended import MALFORMED, NO_CALL, called, why_ended
from core.query.execution_trace import mark


def told_to_call(request: dict[str, Any], name: str) -> dict[str, Any]:
    """`request` with its tools left to the model's choice and a last system block telling
    it to answer by calling `name` once. The tools and the system before it are as they
    were, and so are their cache points."""
    told = {"text": text("question/forced-tool/told").format(tool=name)}
    return request | {
        "toolConfig": request["toolConfig"] | {"toolChoice": {"auto": {}}},
        "system": [*request.get("system", []), told],
    }


def one_call(
    ask: Callable[..., dict[str, Any]],
    request: dict[str, Any],
    tool: dict[str, Any],
    *,
    told: bool,
    holds: Callable[[Any], bool],
) -> tuple[dict[str, Any], dict[str, int]]:
    """The response to `request`, which asks for one call of `tool`, and what every asking
    spent. `told`: it is told to make the call first, and forced only when it makes none
    whose input is in the tool's form (`holds`)."""
    name = tool["toolSpec"]["name"]
    forced = request | {"toolConfig": {"tools": [tool], "toolChoice": {"tool": {"name": name}}}}
    spent: dict[str, int] = {}
    for sent in (told_to_call(forced, name), forced) if told else (forced,):
        response = ask(**sent)
        for kind, count in tokens_of(response.get("usage") or {}).items():
            spent[kind] = spent.get(kind, 0) + count
        call = called(response, name)
        why = why_ended(response, name, malformed=call is not None)
        if (call is not None and holds(call["input"])) or why not in (MALFORMED, NO_CALL):
            break
        if sent is not forced:
            mark("writer.asked_again", tool=name, why=why)
    return response, spent
