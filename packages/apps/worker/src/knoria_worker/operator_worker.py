"""Operator-only Lambda dispatch; application roles receive no permission to invoke it.

The customer-trusted execution role is still shared with the analysis worker. This
entrypoint separates invocations, not the data permissions of compromised worker code.
"""

import json
from typing import Any

from adapters.persistence.artifacts import S3ArtifactStore
from application.settings import get_settings
from knoria_worker import analysis_worker as analysis

ACTIONS = {
    "evaluate": lambda: analysis._evaluate,
    "probe": lambda: analysis._probe,
    "replay": lambda: analysis._replay,
    "promote_version": lambda: analysis._promote_version,
    "discard_version": lambda: analysis._discard_version,
    "scope_probe": lambda: analysis._scope_probe,
    "source_inventory": lambda: analysis._source_inventory,
    "source_probe_inventory": lambda: analysis._source_probe_inventory,
    "copy_manifest": lambda: analysis._copy_manifest,
    "copy_objects": lambda: analysis._copy_objects,
    "copy_catalog": lambda: analysis._copy_catalog,
    "copy_counts": lambda: analysis._copy_counts,
    "copy_connect": lambda: analysis._copy_connect,
    "copy_delete": lambda: analysis._copy_delete,
    "file_attach": lambda: analysis._file_attach,
    "redrive_erasures": lambda: analysis._redrive_erasures,
    # These ordinary operations also have operator CLI commands.
    "ask": analysis.ACTIONS["ask"],
    "publish": analysis.ACTIONS["publish"],
    "source_query": analysis.ACTIONS["source_query"],
    # knoria_ops knowledge-index: the same run a question asks the analysis worker for.
    "knowledge_index": analysis.ACTIONS["knowledge_index"],
    # knoria_ops cases-index: a confirmed case's words and records, as a confirmation starts.
    "verified_prepare": analysis.ACTIONS["verified_prepare"],
}

RESULTS = "ops-results/"


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    action = event.get("action") if isinstance(event, dict) else None
    if not isinstance(action, str) or action not in ACTIONS:
        raise ValueError(f"unknown operator action: {action!r}")
    request = dict(event)
    kept = request.pop("result_key", None)
    if "result_key" in event and not (
        isinstance(kept, str) and kept.startswith(RESULTS) and len(kept) > len(RESULTS)
    ):
        raise ValueError(f"a result is kept under {RESULTS} alone")
    if kept is None:
        return analysis.dispatch(request, context, ACTIONS)
    # Long operator runs keep their outcome, including failures, for the CLI to poll.
    try:
        done = analysis.dispatch(request, context, ACTIONS)
    except Exception as error:
        done = {"failed": f"{type(error).__name__}: {error}"[:1000], "raised": True}
    S3ArtifactStore(get_settings().artifact_bucket).put_json(kept, json.dumps(done, default=str))
    return done
