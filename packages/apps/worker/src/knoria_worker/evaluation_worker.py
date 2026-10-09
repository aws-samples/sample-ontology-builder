"""The evaluation Lambda admits one action and server-stored record identifiers only."""

from typing import Any

from knoria_worker.analysis_worker import handler as run


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    if (
        not isinstance(event, dict)
        or set(event) != {"action", "project_id", "run_id"}
        or event["action"] != "evaluate_registered"
        or any(
            not isinstance(event[name], str) or not 1 <= len(event[name].strip()) <= 240
            for name in ("project_id", "run_id")
        )
    ):
        raise ValueError("the evaluation worker accepts only a registered evaluation's IDs")
    return run(
        {
            "action": "evaluate_registered",
            "project_id": event["project_id"],
            "run_id": event["run_id"],
        },
        context,
    )
