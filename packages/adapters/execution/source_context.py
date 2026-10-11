"""An idempotent Standard workflow, separate from document and source analysis."""

import json

import boto3
from botocore.exceptions import ClientError

from application.projects.source_context_store import ContextDraft
from core.source_context.model import stable_id

RUNS_AS = {"StepFunctionsContextStarter": ("api",)}


class StepFunctionsContextStarter:
    def __init__(self, arn: str) -> None:
        self._arn = arn
        self._sfn = boto3.client("stepfunctions")

    def start(self, draft: ContextDraft, mode: str = "prepare") -> None:
        if mode not in {"prepare", "apply"}:
            raise ValueError("unknown source context action")
        payload = {
            "project_id": draft.project_id,
            "draft_id": draft.id,
            "attempt": draft.attempt,
            "mode": mode,
            "revision": draft.confirmed_revision if mode == "apply" else "",
        }
        name = "context-" + stable_id(
            draft.project_id, draft.id, mode, str(draft.attempt), payload["revision"]
        )
        try:
            self._sfn.start_execution(
                stateMachineArn=self._arn,
                name=name,
                input=json.dumps(payload, sort_keys=True, separators=(",", ":")),
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ExecutionAlreadyExists":
                raise
