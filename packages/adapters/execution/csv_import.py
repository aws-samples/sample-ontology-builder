"""A CSV import run on Step Functions: the CsvImportStarter of application.projects.csv_import."""

import json
import uuid

import boto3

from application.projects.csv_import import source_ids
from application.projects.source_store import (
    Source,
)

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py).
RUNS_AS = {
    "StepFunctionsCsvImportStarter": ("api",),
}


class StepFunctionsCsvImportStarter:
    def __init__(self, state_machine_arn: str) -> None:
        self._arn = state_machine_arn
        self._sfn = boto3.client("stepfunctions")

    def start(self, source: Source) -> None:
        self._sfn.start_execution(
            stateMachineArn=self._arn,
            name=f"{source.id}-{uuid.uuid4().hex[:8]}",
            input=json.dumps(source_ids(source)),
        )
