"""The JSON preparation Lambda admits one action and server-stored upload IDs only.

Preparing a file reads up to 1 GiB on its own concurrency, apart from the analysis
worker's questions and imports (app-stack.ts, JsonPrepareWorker)."""

import re
from typing import Any

from knoria_worker.analysis_worker import handler as run


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    if (
        not isinstance(event, dict)
        or set(event) != {"action", "project_id", "upload_id", "token"}
        or event["action"] != "json_prepare"
        or any(
            not isinstance(event[name], str) or not 1 <= len(event[name].strip()) <= 240
            for name in ("project_id", "upload_id")
        )
        or not isinstance(event["token"], str)
        or not re.fullmatch(r"[0-9a-f]{32}", event["token"])
    ):
        raise ValueError("the JSON worker accepts only a stored upload's IDs")
    return run(
        {
            "action": "json_prepare",
            "project_id": event["project_id"],
            "upload_id": event["upload_id"],
            "token": event["token"],
        },
        context,
    )
