"""Store private timings beside the question, under its existing deletion/IAM prefix."""

import json
import logging

from application.artifacts import ArtifactStore
from core.query.execution_trace import Trace

log = logging.getLogger(__name__)


def keep(artifacts: ArtifactStore, trace: Trace) -> None:
    project, question = trace.identity["project_id"], trace.identity["question_id"]
    key = f"projects/{project}/questions/{question}/traces/{trace.id}.json"
    try:
        artifacts.put_json(key, json.dumps(trace.payload(), ensure_ascii=False))
        log.info("execution.trace project=%s question=%s trace=%s", project, question, trace.id)
    except Exception:
        # Never mask an answer or turn a metrics failure into another calculation.
        log.exception("execution.trace_missing question=%s trace=%s", question, trace.id)
