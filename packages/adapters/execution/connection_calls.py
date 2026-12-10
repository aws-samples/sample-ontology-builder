"""The API's calls of the connection functions (way B): discovery and the provisioner run
in their own Lambdas with their own roles, so the API's role holds neither the account's
inventory reads nor any write of the provisioner's. Locally (no function named) the same
code runs in this process, with the caller's credentials."""

import json
from typing import Any

import boto3

from application.projects.connection_service import ConnectionRefused
from core.sources.managed_connection import Database

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "LambdaDiscovery": ("api",),
    "LambdaProvisioner": ("api",),
}


def _payload(response: dict[str, Any]) -> dict[str, Any]:
    body = json.loads(response["Payload"].read() or b"{}")
    if response.get("FunctionError"):
        raise RuntimeError(f"connection function failed: {body.get('errorType', 'error')}")
    return body


class LambdaDiscovery:
    def __init__(self, function_name: str) -> None:
        self._function = function_name
        self._lambda = boto3.client("lambda")

    def databases(self) -> list[Database]:
        body = _payload(self._lambda.invoke(FunctionName=self._function, Payload=b"{}"))
        return [Database.model_validate(d) for d in body.get("databases", [])]


class LambdaProvisioner:
    def __init__(self, function_name: str) -> None:
        self._function = function_name
        self._lambda = boto3.client("lambda")

    def _event(self, op: str, project_id: str, connection_id: str, **more: str) -> bytes:
        return json.dumps(
            {"op": op, "project_id": project_id, "connection_id": connection_id, **more}
        ).encode()

    def secret(
        self, project_id: str, connection_id: str, username: str, encrypted_password: str
    ) -> None:
        # At once: the password as CloudFront encrypted it goes in this request only; the
        # provisioner alone decrypts it, into the secret.
        done = _payload(
            self._lambda.invoke(
                FunctionName=self._function,
                Payload=self._event(
                    "secret",
                    project_id,
                    connection_id,
                    username=username,
                    encrypted_password=encrypted_password,
                ),
            )
        )
        if done.get("status") == "refused":
            raise ConnectionRefused(str(done["code"]))

    def provision(self, project_id: str, connection_id: str) -> None:
        self._lambda.invoke(
            FunctionName=self._function,
            InvocationType="Event",
            Payload=self._event("provision", project_id, connection_id),
        )

    def remove(self, project_id: str, connection_id: str) -> None:
        self._lambda.invoke(
            FunctionName=self._function,
            InvocationType="Event",
            Payload=self._event("remove", project_id, connection_id),
        )
