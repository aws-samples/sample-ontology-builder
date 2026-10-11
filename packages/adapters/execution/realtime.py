"""Send only the application's small notification contract through API Gateway."""

import json
from collections.abc import Iterator
from contextlib import contextmanager

import boto3
from botocore.config import Config
from botocore.exceptions import (
    ClientError,
    ConnectionClosedError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)

from application.realtime import Gone, Transient, Unreachable

RUNS_AS = {"Management": ("realtime",)}

# The gateway's answers for a send that may go through shortly (application/realtime.py
# retries them a bounded number of times per connection, then drops the connection).
_TRANSIENT = frozenset(
    {
        "LimitExceededException",
        "TooManyRequestsException",
        "ThrottlingException",
        "ThrottledException",
        "InternalServerErrorException",
        "ServiceUnavailableException",
    }
)
_NETWORK = (ConnectionClosedError, ConnectTimeoutError, EndpointConnectionError, ReadTimeoutError)


@contextmanager
def _classified() -> Iterator[None]:
    """Gone, Unreachable (forbidden) or Transient (throttled, 5xx, network); others as raised."""
    try:
        yield
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code", "")
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
        if code == "GoneException" or status == 410:
            raise Gone() from error
        if code == "ForbiddenException" or status == 403:
            raise Unreachable() from error
        if code in _TRANSIENT or status == 429 or status >= 500:
            raise Transient() from error
        raise
    except _NETWORK as error:
        raise Transient() from error


class Management:
    def __init__(self, endpoint: str) -> None:
        # The endpoint is deployment configuration, never a header or message argument.
        # One try a call: the bounded per-connection retry is the service's, so one slow
        # peer cannot spend a batch's time in botocore's own backoff.
        self._client = boto3.client(
            "apigatewaymanagementapi",
            endpoint_url=endpoint,
            config=Config(
                retries={"mode": "standard", "total_max_attempts": 1},
                connect_timeout=2,
                read_timeout=3,
            ),
        )

    def send(self, id: str, message: dict[str, object]) -> None:
        body = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode()
        if len(body) > 24_000:
            raise ValueError("notification exceeds its contract")
        with _classified():
            self._client.post_to_connection(ConnectionId=id, Data=body)

    def close(self, id: str) -> None:
        with _classified():
            self._client.delete_connection(ConnectionId=id)
