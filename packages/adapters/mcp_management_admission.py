"""Per-owner admission before invoking Lambda, stored in the API's main table."""

import hashlib
import logging
import math
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from application.mcp_oauth.management import (
    MANAGEMENT_LEASE_SECONDS,
    ManagementBusy,
    ManagementUnavailable,
)

RUNS_AS = {"DynamoManagementAdmission": ("api",)}
LEASE_SECONDS = MANAGEMENT_LEASE_SECONDS
log = logging.getLogger(__name__)
CAPACITY = 8 * 60


def next_record(prior: dict[str, Any], now: int) -> dict[str, Any]:
    at = max(now, int(prior.get("at", now)))
    credit = min(
        CAPACITY, int(prior.get("credit", CAPACITY)) + (at - int(prior.get("at", at))) * 30
    )
    if int(prior.get("busy_until", 0)) > now:
        raise ManagementBusy(2)
    if credit < 60:
        raise ManagementBusy(math.ceil((60 - credit) / 30))
    return {
        "at": at,
        "credit": credit - 60,
        "busy_until": now + LEASE_SECONDS,
        "nonce": secrets.token_hex(16),
        "expires_at": now + 86400,
    }


class MemoryManagementAdmission:
    def __init__(self, now: Callable[[], int] = lambda: int(time.time())) -> None:
        self.now = now
        self.rows: dict[str, dict[str, Any]] = {}
        self.lock = threading.Lock()

    @contextmanager
    def hold(self, owner: str) -> Iterator[None]:
        with self.lock:
            current = next_record(self.rows.get(owner, {}), self.now())
            self.rows[owner] = current
        uncertain = False
        try:
            yield
        except ManagementUnavailable as error:
            uncertain = error.uncertain
            raise  # An uncertain invocation may still be executing; keep its lease.
        finally:
            with self.lock:
                if not uncertain and self.rows.get(owner, {}).get("nonce") == current["nonce"]:
                    self.rows[owner]["busy_until"] = 0


class DynamoManagementAdmission:
    def __init__(self, table_name: str, now: Callable[[], int] = lambda: int(time.time())) -> None:
        self.table = boto3.resource("dynamodb").Table(table_name)
        self.now = now

    def acquire(self, owner: str) -> tuple[dict[str, str], str]:
        key = {
            "PK": "MCP_MANAGEMENT#" + hashlib.sha256(owner.encode()).hexdigest(),
            "SK": "ADMISSION",
        }
        try:
            for _ in range(4):
                prior = self.table.get_item(Key=key, ConsistentRead=True).get("Item", {})
                current = next_record(prior, self.now())
                condition = (
                    {
                        "ConditionExpression": "#nonce = :before",
                        "ExpressionAttributeNames": {"#nonce": "nonce"},
                        "ExpressionAttributeValues": {":before": prior["nonce"]},
                    }
                    if prior
                    else {"ConditionExpression": "attribute_not_exists(PK)"}
                )
                try:
                    self.table.put_item(Item={**key, **current}, **condition)
                    return key, current["nonce"]
                except ClientError as error:
                    if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                        raise
            raise ManagementBusy()
        except (ClientError, BotoCoreError) as error:
            raise ManagementUnavailable("Management admission is unavailable.") from error

    @contextmanager
    def hold(self, owner: str) -> Iterator[None]:
        key, nonce = self.acquire(owner)
        uncertain = False
        try:
            yield
        except ManagementUnavailable as error:
            uncertain = error.uncertain
            raise
        finally:
            if not uncertain:
                self.release(key, nonce)

    def release(self, key: dict[str, str], nonce: str) -> None:
        try:
            self.table.update_item(
                Key=key,
                UpdateExpression="SET busy_until = :zero",
                ConditionExpression="#nonce = :nonce",
                ExpressionAttributeNames={"#nonce": "nonce"},
                ExpressionAttributeValues={":zero": 0, ":nonce": nonce},
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                log.warning(
                    "mcp.management_lease_release_failed",
                    extra={"failure_type": type(error).__name__},
                )
        except BotoCoreError as error:
            log.warning(
                "mcp.management_lease_release_failed", extra={"failure_type": type(error).__name__}
            )
