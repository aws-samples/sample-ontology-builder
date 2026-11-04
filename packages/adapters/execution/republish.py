import json
from dataclasses import dataclass
from typing import Any

import boto3
from botocore.exceptions import ClientError

from application.analysis.republish import PublicationJob, PublicationStartRefused

RUNS_AS = {"PublicationStarter": ("api",)}


@dataclass
class PublicationStarter:
    arn: str

    def __call__(self, job: PublicationJob) -> None:
        client = boto3.client("stepfunctions")
        payload: dict[str, Any] = {
            "project_id": job.project_id,
            "run_id": job.run_id,
            "job_id": job.id,
            "republish": True,
        }
        try:
            client.start_execution(stateMachineArn=self.arn, name=job.id, input=json.dumps(payload))
        except ClientError as error:
            if error.response["Error"]["Code"] in {
                "AccessDeniedException",
                "InvalidArn",
                "InvalidName",
                "InvalidExecutionInput",
                "StateMachineDoesNotExist",
                "StateMachineDeleting",
                "ValidationException",
            }:
                raise PublicationStartRefused("후보 준비 작업을 시작하지 못했습니다.") from error
            raise
