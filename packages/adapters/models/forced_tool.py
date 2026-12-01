"""A forced tool call asked as the 5.5 models take it, for every model.

The paths ask the model for one answer of a known shape by forcing a tool call
(toolChoice `{"tool": {"name": N}}`) and read the call's input (`toolUse`). Claude Sonnet
5.5 and Opus 5.5 refuse a forced tool choice (`tool_choice: type "tool" and "any" are not
supported for this model`, as model_smoke shows). The client asks such a request one of
two ways, by its schema, never by its model (Haiku 5.5, which takes a forced call, is
asked as the others are):

- as Converse structured output (outputConfig.textFormat json_schema), which constrains
  the text to the schema, when the schema has a strict form (strict_schema) within
  structured output's limits (fits): every path's schema but record_query's;
- else with the tool left to the model's choice (toolChoice auto) and a last system line
  telling it to call the tool once (as_chosen_call): record_query, whose QuerySpec no
  strict grammar holds.

Either way the paths read the response they read today: a toolUse of that name with the
answer, stopReason tool_use. Their own validation (pydantic) still holds the answer to
every constraint the strict schema takes out: a list of at least two is still refused at
one.

Structured output has no tools: a call and its result sent back (intent._sent_back) are
told as the JSON it answered and the result's text, as Bedrock refuses toolUse and
toolResult blocks without a toolConfig. The system prompt and its cache points are left
as they are; the tools were before them in the cached prefix, the schema is not part of
it. Asked as a chosen call, the request keeps its tools, its calls and its results.

An answer cut at its maxTokens (stopReason max_tokens) is said, by the tool asked and the
model (cut): the path reads no call and falls back or refuses, so without it a budget too
small for the model's reasoning shows as a path that quietly stops helping (linking's
record_tables at 400 on Sonnet 5.5).
"""

import copy
import json
import logging
from typing import Any

from application.questions.emf import say
from core.prompts import text

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "ForcedToolAsOutput": ("answerer", "api", "steward", "worker"),
}

log = logging.getLogger(__name__)

# What structured output decodes a string to besides any text (its API's list).
FORMATS = frozenset(
    {"date-time", "time", "date", "duration", "email", "hostname", "uri", "ipv4", "ipv6", "uuid"}
)
# Constraints structured output refuses: taken out, said in the description.
UNSUPPORTED = (
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "maxItems",
    "uniqueItems",
    "minProperties",
    "maxProperties",
    "contains",
    "minContains",
    "maxContains",
)
# Annotations of another tool's dialect, which say nothing structured output reads.
DROPPED = ("discriminator",)


class NoStrictForm(ValueError):
    """A schema structured output cannot hold without changing what it allows."""


def strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """`schema` as structured output takes it (a new schema; `schema` is not changed):

    - every object closed: additionalProperties false, `$defs` included;
    - a property with a default required, the model writing the default when it has
      nothing else: structured output writes the required properties first and the rest
      after, so an order the schema keeps on purpose (sparql.SparqlAnswer's reason before
      its verdict) held only so (Opus 5.5: answerable written first, its reason lost
      into the query in 6 of 6; required, in order in 6 of 6);
    - a map (additionalProperties a schema) whose keys are an enum (propertyNames): an
      object with those keys as optional properties; a map of free keys has no strict
      form (NoStrictForm);
    - oneOf as anyOf (an answer matches one branch either way); a discriminator dropped;
    - minItems above 1, numeric bounds, string lengths, maxItems, uniqueItems and the
      like (UNSUPPORTED), a format it does not decode (FORMATS): taken out, each said at
      the end of the field's description as `name: value`.
    """
    return _strict(copy.deepcopy(schema))


def _strict(node: Any) -> Any:
    if isinstance(node, list):
        return [_strict(n) for n in node]
    if not isinstance(node, dict):
        return node
    said: list[str] = []
    for name in UNSUPPORTED:
        if name in node:
            said.append(f"{name}: {json.dumps(node.pop(name))}")
    if isinstance(node.get("minItems"), int) and node["minItems"] > 1:
        said.append(f"minItems: {node.pop('minItems')}")
    if "format" in node and node["format"] not in FORMATS:
        said.append(f"format: {node.pop('format')}")
    for name in DROPPED:
        node.pop(name, None)
    if "oneOf" in node:
        node["anyOf"] = node.get("anyOf", []) + node.pop("oneOf")
    if node.get("type") == "object" or "properties" in node:
        _closed(node)
    if said:
        described = node.get("description", "")
        node["description"] = f"{described} ({'; '.join(said)})".strip()
    for name in ("properties", "$defs", "definitions"):
        if isinstance(node.get(name), dict):
            node[name] = {k: _strict(v) for k, v in node[name].items()}
    for name in ("items", "anyOf", "allOf", "prefixItems", "not"):
        if name in node:
            node[name] = _strict(node[name])
    return node


def _closed(node: dict[str, Any]) -> None:
    """An object closed to the properties it names (a map of enum keys named by them),
    each property with a default required, in the order they are named."""
    values = node.get("additionalProperties", False)
    if values is not False:
        keys = node.pop("propertyNames", {}).get("enum")
        if not keys:
            raise NoStrictForm(
                "a map of free keys (additionalProperties a schema, no propertyNames enum) "
                "has no strict form"
            )
        value = values if isinstance(values, dict) else {}
        properties = node.setdefault("properties", {})
        for key in keys:
            properties.setdefault(key, copy.deepcopy(value))
    node["additionalProperties"] = False
    properties = node.get("properties", {})
    required = set(node.get("required", []))
    required |= {k for k, v in properties.items() if isinstance(v, dict) and "default" in v}
    if required:
        node["required"] = [k for k in properties if k in required] + sorted(
            required - set(properties)
        )


def forced_tool(request: dict[str, Any]) -> dict[str, Any] | None:
    """The tool `request` forces (its toolSpec), or None: it forces none."""
    config = request.get("toolConfig") or {}
    name = (config.get("toolChoice") or {}).get("tool", {}).get("name")
    if not name:
        return None
    specs = [t["toolSpec"] for t in config.get("tools", []) if "toolSpec" in t]
    spec = next((s for s in specs if s.get("name") == name), None)
    if spec is None:
        raise ValueError(f"the forced tool {name!r} is not among the request's tools")
    return spec


# Structured output's explicit limits on a request's schemas (Anthropic's structured-outputs
# documentation, "Schema complexity limits"): properties not required, and properties of
# a union type (anyOf, a type list). Each of the paths' schemas but record_query's is
# within them (record_table 13 and 8, the most); record_query (102 and 59) is refused as
# a grammar too large even with every annotation and null branch taken out.
OPTIONAL_LIMIT = 24
UNION_LIMIT = 16


def fits(schema: dict[str, Any]) -> bool:
    """Whether a strict schema is within structured output's explicit limits."""
    optional = unions = 0
    stack: list[Any] = [schema]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, dict):
            properties = node.get("properties")
            if isinstance(properties, dict):
                required = set(node.get("required", []))
                optional += sum(1 for name in properties if name not in required)
                unions += sum(
                    1
                    for p in properties.values()
                    if isinstance(p, dict) and ("anyOf" in p or isinstance(p.get("type"), list))
                )
            stack.extend(node.values())
    return optional <= OPTIONAL_LIMIT and unions <= UNION_LIMIT


def asked_as(request: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    """`request`, forcing `spec`, as it is sent: as structured output when its schema has
    a strict form within the limits (as_structured_output), else with the tool left to the
    model's choice and told to call it (as_chosen_call)."""
    try:
        strict = strict_schema(spec["inputSchema"]["json"])
    except NoStrictForm:
        return as_chosen_call(request, spec)
    if not fits(strict) or _digest(strict) in _GRAMMAR_REFUSED:
        return as_chosen_call(request, spec)
    return as_structured_output(request, spec, strict)


# The strict schemas Bedrock refused as a grammar too large though within fits' explicit
# limits (record_definition's, read with a concept's name: 2026-12-01, every draft of a
# concept a 500): asked as a chosen call from then on, in this process.
_GRAMMAR_REFUSED: set[str] = set()


def _digest(strict: dict[str, Any]) -> str:
    import hashlib

    return hashlib.sha256(json.dumps(strict, sort_keys=True).encode()).hexdigest()


def grammar_too_large(error: Exception) -> bool:
    """Whether Bedrock refused a structured output's schema as a grammar too large."""
    response = getattr(error, "response", None)
    code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
    return code == "ValidationException" and "grammar is too large" in str(error)


def as_chosen_call(request: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    """`request` with its tools left to the model's choice (toolChoice auto) and a last
    system block telling it to answer by calling `spec` once. The tools and the system
    before it are as sent, so are their cache points; the calls and results sent back
    stay calls and results. The input is not constrained: the path's validation is what
    holds it, as it was of a forced call."""
    told = {"text": text("question/forced-tool/told").format(tool=spec["name"])}
    return request | {
        "toolConfig": request["toolConfig"] | {"toolChoice": {"auto": {}}},
        "system": [*request.get("system", []), told],
    }


def as_structured_output(
    request: dict[str, Any], spec: dict[str, Any], strict: dict[str, Any]
) -> dict[str, Any]:
    """`request`, forcing `spec`, asked as structured output with `strict`, its schema's
    strict form."""
    schema = json.dumps(strict, ensure_ascii=False)
    definition = {"schema": schema, "name": spec["name"]}
    if spec.get("description"):
        definition["description"] = spec["description"]
    asked = {k: v for k, v in request.items() if k != "toolConfig"}
    asked["outputConfig"] = request.get("outputConfig", {}) | {
        "textFormat": {"type": "json_schema", "structure": {"jsonSchema": definition}}
    }
    if "messages" in request:
        asked["messages"] = [_told(m) for m in request["messages"]]
    return asked


def _told(message: dict[str, Any]) -> dict[str, Any]:
    """A message with a tool call told as the JSON it answered, a result as its text."""
    content = []
    for block in message.get("content", []):
        if "toolUse" in block:
            content.append({"text": json.dumps(block["toolUse"].get("input"), ensure_ascii=False)})
        elif "toolResult" in block:
            content.append({"text": _result_text(block["toolResult"])})
        else:
            content.append(block)
    return message | {"content": content}


def _result_text(result: dict[str, Any]) -> str:
    parts = []
    for part in result.get("content", []):
        if "text" in part:
            parts.append(str(part["text"]))
        elif "json" in part:
            parts.append(json.dumps(part["json"], ensure_ascii=False))
    return "\n".join(parts).strip() or "(빈 결과)"


def as_tool_use(response: dict[str, Any], name: str) -> dict[str, Any]:
    """The structured answer as the forced call `name` would have been read: its text
    blocks as one toolUse of the parsed JSON, stopReason tool_use where it ended its turn.
    An answer that is no JSON object (cut at max tokens, or not kept to the schema) is
    left as the text it is: the path reads no call and says so, as it did of one."""
    message = response.get("output", {}).get("message", {})
    blocks = message.get("content", [])
    if any(b.get("toolUse", {}).get("name") == name for b in blocks):
        return response  # called (as_chosen_call)
    written = "".join(b["text"] for b in blocks if "text" in b)
    try:
        answer = json.loads(written)
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        log.warning(
            "structured.not_json tool=%s stop=%s chars=%d",
            name,
            response.get("stopReason"),
            len(written),
        )
        return response
    call = {"toolUse": {"toolUseId": f"tooluse_{name}", "name": name, "input": answer}}
    content = [b for b in blocks if "text" not in b] + [call]
    stop = response.get("stopReason")
    return response | {
        "output": response["output"] | {"message": message | {"content": content}},
        "stopReason": "tool_use" if stop == "end_turn" else stop,
    }


def cut(name: str, request: dict[str, Any], response: dict[str, Any]) -> None:
    """A forced answer cut at its maxTokens, said as a log line and as the ModelCuts
    metric (emf.py), by tool and model and in all."""
    most = request.get("inferenceConfig", {}).get("maxTokens", 0)
    written = response.get("usage", {}).get("outputTokens", 0)
    model = request.get("modelId", "") or "unknown"
    log.warning("model.cut tool=%s model=%s max_tokens=%s output=%s", name, model, most, written)
    say({"ModelCuts": 1}, {}, (("Tool", "Model"), ()), {"Tool": name, "Model": model})


class ForcedToolAsOutput:
    """A bedrock-runtime client whose Converse asks a forced tool call as structured
    output (asked_as) and answers as the call; any other request, and every other method,
    as the client it wraps."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    def table_pick_cache_key(self, request: dict[str, Any]) -> Any:
        from core.query.table_pick_cache import request_key

        spec = forced_tool(request)
        return request_key(self._client, asked_as(request, spec) if spec else request)

    def converse(self, **request: Any) -> Any:
        spec = forced_tool(request)
        if spec is None:
            return self._client.converse(**request)
        asked = asked_as(request, spec)
        try:
            response = self._client.converse(**asked)
        except Exception as error:
            if "outputConfig" not in asked or not grammar_too_large(error):
                raise
            # Its strict form is within fits' limits but not Bedrock's grammar: asked as a
            # chosen call, as record_query is, and so from then on.
            _GRAMMAR_REFUSED.add(_digest(strict_schema(spec["inputSchema"]["json"])))
            log.warning("structured.grammar_too_large tool=%s", spec["name"])
            response = self._client.converse(**as_chosen_call(request, spec))
        if response.get("stopReason") == "max_tokens":
            cut(spec["name"], request, response)
        return as_tool_use(response, spec["name"])
