"""How a writer's model call that gave no answer to read ended.

A path asks for one tool call. Cut at its output limit, turned away by the provider, past
the model's context, called in a form that does not hold, or ended in words with no call:
each is another failure with another remedy, so each is said by its own code and kept with
what the call spent. Read from the response itself (its stop reason, its blocks), never
guessed from the path having no answer."""

from dataclasses import dataclass
from typing import Any

from core.bedrock import tokens_of
from core.query.execution_trace import annotate

# The output limit reached before the answer was whole.
CUT_OFF = "cut_off"
# The prompt and the answer together past the model's window.
CONTEXT_FULL = "context_full"
# The provider's own refusal (a safety classifier, a guardrail).
REFUSED = "refused"
# A call was made, or begun, whose input is not in the tool's form.
MALFORMED = "malformed"
# The turn ended with no call at all.
NO_CALL = "no_call"

# Converse's stop reasons that say why by themselves.
_BY_STOP = {
    "max_tokens": CUT_OFF,
    "model_context_window_exceeded": CONTEXT_FULL,
    "refusal": REFUSED,
    "content_filtered": REFUSED,
    "guardrail_intervened": REFUSED,
    "malformed_model_output": MALFORMED,
    "malformed_tool_use": MALFORMED,
}


@dataclass(frozen=True)
class Ended:
    """A call that gave no answer: `why` (above), the provider's `stop` reason, whether the
    tool was `called`, and its `tokens` (billed though it answered nothing)."""

    why: str
    stop: str
    called: bool
    tokens: dict[str, int]


def stopped(response: dict[str, Any]) -> bool:
    """Whether the response ended before its turn was whole (cut, turned away, broken)."""
    return response.get("stopReason") in _BY_STOP


def calls(response: dict[str, Any]) -> list[dict[str, Any]]:
    """Every tool call the response makes, in its order."""
    return [b["toolUse"] for b in _blocks(response) if "toolUse" in b]


def called(response: dict[str, Any], tool: str) -> dict[str, Any] | None:
    """The response's call of `tool` (its last, when it makes several), when it is whole:
    none of an answer cut at its limit, whose input can stop in the middle of what it
    writes."""
    return None if stopped(response) else _call(response, tool)


def why_ended(response: dict[str, Any], tool: str, *, malformed: bool = False) -> str:
    """Why a response has no answer to read (`malformed`: it called `tool`, in a form that
    did not hold)."""
    stop = str(response.get("stopReason") or "")
    return _BY_STOP.get(stop) or (MALFORMED if malformed or _begun(response) else NO_CALL)


def ended(response: dict[str, Any], tool: str, *, malformed: bool = False) -> Ended:
    """How a response with no answer to read ended (why_ended), noted on the path's span as
    well."""
    stop = str(response.get("stopReason") or "")
    call = _call(response, tool) is not None
    why = why_ended(response, tool, malformed=malformed)
    tokens = tokens_of(response.get("usage") or {})
    annotate(unanswered=why, stop=stop, called=call, output_tokens=tokens["output"])
    return Ended(why, stop, call, tokens)


def _blocks(response: dict[str, Any]) -> list[dict[str, Any]]:
    message = (response.get("output") or {}).get("message") or {}
    return [b for b in message.get("content") or [] if isinstance(b, dict)]


def _call(response: dict[str, Any], tool: str) -> dict[str, Any] | None:
    # A response naming no tool is a call of the one asked (a forced call's).
    return next((c for c in reversed(calls(response)) if c.get("name", tool) == tool), None)


def _begun(response: dict[str, Any]) -> bool:
    """Whether what it wrote as text is an object begun and not held to its form: a call
    asked as structured output comes back as its text when that is no whole object
    (adapters.models.forced_tool.as_tool_use)."""
    text = "".join(str(b["text"]) for b in _blocks(response) if "text" in b)
    return text.lstrip().startswith("{")
