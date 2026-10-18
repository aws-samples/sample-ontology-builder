"""Allowlisted projections of DynamoDB stream images. No body leaves this module."""

import json
from typing import Any

from application.realtime import Change, Kind


def _json(item: dict[str, Any], key: str) -> dict[str, Any]:
    value = item.get(key, "{}")
    try:
        decoded = json.loads(value) if isinstance(value, str) else value
    except ValueError, TypeError:
        return {}
    return decoded if isinstance(decoded, dict) else {}


def changed(id: str, item: dict[str, Any]) -> Change | None:
    partition, sort = item.get("PK", ""), item.get("SK", "")
    if isinstance(partition, str) and partition.startswith("PROJECT_GRAPH#"):
        if not str(sort).startswith("HEAD#"):
            return None
        return Change(
            id=id[:128],
            project_id=partition.removeprefix("PROJECT_GRAPH#").rsplit("#", 1)[0][:160],
            kind="knowledge",
            resource_id="",
        )
    if not isinstance(partition, str) or not partition.startswith("PROJECT#"):
        return None
    project = partition.removeprefix("PROJECT#")
    prefix, _, resource = str(sort).partition("#")
    kind: Kind
    related, user = "", ""
    if prefix == "ANALYSIS":
        kind, related = "analysis", item.get("source_id") or _json(item, "run").get("source_id", "")
    elif prefix == "ANALYSIS_PROGRESS":
        run, _, rest = resource.partition("#")
        if not rest.startswith("STEP#"):
            return None  # Per-query hashes never fan out.
        kind, resource = "analysis_progress", run
    elif prefix == "QUESTION":
        body = _json(item, "question")
        kind, user = "question", body.get("asked_by", "")
        related = str(item.get("conversation_id", ""))
    elif prefix == "AGENTTURN":
        kind, user = "agent_turn", str(item.get("user", ""))
        related = str(item.get("conversation_id", ""))
    elif prefix == "CHAT":
        kind, user = "knowledge_chat", str(item.get("started_by", ""))
    elif prefix == "EVALIMPORT":
        kind, user = "evaluation_import", str(item.get("user", ""))
    elif prefix in ("EVALRUN", "EVALRESULT"):
        kind, resource = "evaluation", resource.split("#", 1)[0]
    elif prefix in ("SOURCE_CONTEXT_DRAFT", "SOURCE_CONTEXT_HEAD", "SOURCE_CONTEXT_RUN"):
        kind = "source_context"
        related = _json(item, "body").get("source_id", "")
    elif prefix == "SOURCE":
        kind = "source"
    elif prefix in {"DOC_COLLECTION", "DOC_IMPORT"}:
        kind = "document_collection"
        related = _json(item, "body").get("collection_id", "")
    elif prefix in {"DOCUMENT", "COLLECTION_DOCUMENT"}:
        kind = "document"
    elif prefix == "UPLOAD":
        kind = "upload"
    elif prefix == "KNOWLEDGE":
        kind = "knowledge"
    elif prefix == "NOTICE" and resource == "knowledge":
        kind, resource = "knowledge", ""
    elif sort == "EXPANSION#DOCUMENT_ACCESS_EPOCH" or prefix == "MEMBER" or sort == "META":
        kind, resource = "access", ""
    else:
        return None
    # Defensive limits even for malformed records; event payloads stay far below a frame.
    return Change(
        id=id[:128],
        project_id=project[:160],
        kind=kind,
        resource_id=resource[:256],
        related_id=str(related)[:256],
        user=str(user),
    )
