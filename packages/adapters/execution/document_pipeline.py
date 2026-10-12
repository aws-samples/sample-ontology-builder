"""A document's analysis on Step Functions, its graph loaded and its pages' lines found by
our Lambda functions (application.documents.document_pipeline)."""

import json
from datetime import UTC, datetime

import boto3

from adapters.execution import lambdas
from application.documents.document_pipeline import GraphLoader, OcrFn
from core.documents.model import (
    Box,
    Document,
)

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "StepFunctionsDocumentStarter": ("api",),
}


def lambda_ocr(function_name: str) -> OcrFn | None:
    if not function_name:
        return None

    def detect(key: str) -> list[tuple[Box, str]]:
        body = lambdas.call(function_name, {"key": key})
        return [
            (
                Box(**dict(zip(("left", "top", "width", "height"), line["box"], strict=True))),
                line["text"],
            )
            for line in body["lines"]
        ]

    return detect


def lambda_graph_loader(function_name: str) -> GraphLoader | None:
    if not function_name:
        return None

    def load(
        project_id: str, document_id: str, key: str | None, version: int | None = None
    ) -> None:
        body = {
            "project_id": project_id,
            "document_id": document_id,
            "key": key,
            "version": version,
        }
        if key is None:
            lambdas.start(function_name, body)
            return
        result = lambdas.call(function_name, body, read_timeout=300)
        if not result.get("loaded"):
            raise RuntimeError("Document graph publication was not confirmed")

    return load


class StepFunctionsDocumentStarter:
    def __init__(self, state_machine_arn: str) -> None:
        self._arn = state_machine_arn
        self._sfn = boto3.client("stepfunctions")

    def start(self, document: Document) -> None:
        self._sfn.start_execution(
            stateMachineArn=self._arn,
            name=f"{document.id}-{datetime.now(UTC):%H%M%S%f}"[:80],
            input=json.dumps(
                {
                    "project_id": document.project_id,
                    "document_id": document.id,
                    "started_at": document.started_at.isoformat() if document.started_at else None,
                }
            ),
        )
