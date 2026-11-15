"""Emit only validated audit outbox items, never entire authorization-table stream records."""

import json
from typing import Any

FIELDS = {
    "event_id",
    "at",
    "event",
    "actor_type",
    "actor_id",
    "request_id",
    "ip_fingerprint",
    "owner",
    "client_id",
    "connection_id",
    "scope",
    "generation",
    "result",
    "owner_epoch",
    "affected_connections",
}


def handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    failures = []
    for record in event.get("Records", []):
        image = record.get("dynamodb", {}).get("NewImage", {})
        if record.get("eventName") != "INSERT" or not image.get("PK", {}).get("S", "").startswith(
            "AUDIT#"
        ):
            continue
        try:
            audit = json.loads(image["value"]["S"])
            if set(audit) != FIELDS or not isinstance(audit.get("event_id"), str):
                raise ValueError("Invalid audit shape.")
            print(json.dumps(audit, ensure_ascii=False, separators=(",", ":")))
        except ValueError, TypeError, KeyError:
            failures.append({"itemIdentifier": record["dynamodb"]["SequenceNumber"]})
    return {"batchItemFailures": failures}
