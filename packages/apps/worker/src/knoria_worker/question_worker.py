"""The MCP question worker admits only server-stored question IDs, never analysis/erase actions."""

from typing import Any

from knoria_worker.analysis_worker import handler as run


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    if (
        not isinstance(event, dict)
        or set(event) != {"action", "project_id", "question_id"}
        or event["action"] != "ask"
        or any(
            not isinstance(event[name], str) or not 1 <= len(event[name].strip()) <= 240
            for name in ("project_id", "question_id")
        )
    ):
        raise ValueError("the question worker accepts only stored question IDs")
    return run(
        {
            "action": "ask",
            "project_id": event["project_id"],
            "question_id": event["question_id"],
        },
        context,
    )
