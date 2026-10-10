"""Start JSON preparation in the worker using stored upload IDs only."""

import json

import boto3

RUNS_AS = {"LambdaJsonPreparer": ("api",)}


class LambdaJsonPreparer:
    def __init__(self, function_name: str):
        self._function = function_name
        self._lambda = boto3.client("lambda")

    def start(self, project_id: str, upload_id: str, token: str) -> None:
        self._lambda.invoke(
            FunctionName=self._function,
            InvocationType="Event",
            Payload=json.dumps(
                {
                    "action": "json_prepare",
                    "project_id": project_id,
                    "upload_id": upload_id,
                    "token": token,
                }
            ).encode(),
        )
