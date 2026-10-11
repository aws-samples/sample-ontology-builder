"""Send only the application's small notification contract through API Gateway."""

import json

import boto3
from botocore.exceptions import ClientError

from application.realtime import Gone

RUNS_AS = {"Management": ("realtime",)}


class Management:
    def __init__(self, endpoint: str) -> None:
        # The endpoint is deployment configuration, never a header or message argument.
        self._client = boto3.client("apigatewaymanagementapi", endpoint_url=endpoint)

    def send(self, id: str, message: dict[str, object]) -> None:
        body = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode()
        if len(body) > 24_000:
            raise ValueError("notification exceeds its contract")
        try:
            self._client.post_to_connection(ConnectionId=id, Data=body)
        except ClientError as error:
            if error.response["Error"]["Code"] == "GoneException":
                raise Gone() from error
            raise

    def close(self, id: str) -> None:
        try:
            self._client.delete_connection(ConnectionId=id)
        except ClientError as error:
            if error.response["Error"]["Code"] == "GoneException":
                raise Gone() from error
            raise
