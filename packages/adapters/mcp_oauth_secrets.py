"""Only the authorization server reads the upstream login credentials and IP HMAC key."""

import json
import threading
import time

import boto3

RUNS_AS = {"OAuthSecrets": ("mcp_auth",)}


class OAuthSecrets:
    def __init__(self, arn: str, client_id: str) -> None:
        self.arn, self.client_id = arn, client_id
        self.client = boto3.client("secretsmanager")
        self._value: dict[str, str] | None = None
        self._until = 0.0
        self._lock = threading.Lock()

    def _read(self) -> dict[str, str]:
        with self._lock:
            if self._value is not None and self._until > time.monotonic():
                return self._value
            response = self.client.get_secret_value(SecretId=self.arn)
            value = json.loads(response["SecretString"])
            if (
                not isinstance(value, dict)
                or value.get("client_id") != self.client_id
                or not isinstance(value.get("client_secret"), str)
                or not value["client_secret"]
                or not isinstance(value.get("ip_hmac_key"), str)
                or len(value["ip_hmac_key"]) < 32
            ):
                raise ValueError("Invalid authorization server secret configuration.")
            self._value = value
            self._until = time.monotonic() + 60
            return value

    def client_secret(self) -> str:
        return self._read()["client_secret"]

    def ip_hmac_key(self) -> str:
        return self._read()["ip_hmac_key"]
