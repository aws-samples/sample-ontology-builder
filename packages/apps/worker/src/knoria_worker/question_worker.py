"""The MCP question worker admits only server-stored question IDs, never analysis/erase actions,
being woken for a project before one of its questions comes, and a stored turn's ID, whose
first question it begins before the turn's agent asks it."""

from typing import Any

from knoria_worker.analysis_worker import handler as run

# What each action it admits is told, all of it and nothing else.
_ADMITTED = {
    "ask": ("project_id", "question_id"),
    "ahead": ("project_id", "turn_id"),
    "wake": ("project_id",),
}


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    action = event.get("action") if isinstance(event, dict) else None
    told = _ADMITTED.get(action) if isinstance(action, str) else None
    if (
        told is None
        or set(event) != {"action", *told}
        or any(
            not isinstance(event[name], str) or not 1 <= len(event[name].strip()) <= 240
            for name in told
        )
    ):
        raise ValueError("the question worker accepts only stored question IDs")
    return run({"action": action, **{name: event[name] for name in told}}, context)
