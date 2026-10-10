"""A CSV import run on Step Functions: the CsvImportStarter of application.projects.csv_import."""

import json
import uuid

import boto3

from application.projects.csv_import import source_ids
from application.projects.source_store import (
    FileConfig,
    Source,
)

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "StepFunctionsCsvImportStarter": ("api",),
}


class StepFunctionsCsvImportStarter:
    def __init__(self, state_machine_arn: str, file_state_machine_arn: str = "") -> None:
        self._arn = state_machine_arn
        self._file_arn = file_state_machine_arn
        self._sfn = boto3.client("stepfunctions")

    def start(self, source: Source) -> None:
        arn = self._file_arn if isinstance(source.config, FileConfig) else self._arn
        if not arn:
            raise ValueError("파일 가져오기 작업이 설정되지 않았습니다.")
        self._sfn.start_execution(
            stateMachineArn=arn,
            name=f"{source.id}-{uuid.uuid4().hex[:8]}",
            input=json.dumps(source_ids(source)),
        )
