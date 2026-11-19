"""Stored prompt sets (core/prompts): their bytes in the artifact bucket
(`prompts/sets/<id>.json`), and the set a person applied on the prompt screen in the
table (PROMPTS / ACTIVE), with every application kept beside it (PROMPTS / APPLIED#…).

The readers are installed wherever a model client is made (adapters/models/bedrock),
since a process that asks a model is the one that reads the prompts it sends, and where
a set is checked or switched to before any client is made (an evaluation's start and
its worker)."""

import os
import secrets
from datetime import UTC, datetime
from typing import Any

import boto3
from botocore.exceptions import ClientError

from application.prompt_store import Conflict
from core import prompts

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "read_set": ("answerer", "api", "steward", "worker"),
    "read_activation": ("answerer", "api", "steward", "worker"),
    "PromptStore": ("api", "operator"),
}

PK = "PROMPTS"
ACTIVE = "ACTIVE"
APPLIED = "APPLIED#"


def read_set(set_id: str) -> bytes:
    """The stored bytes of the set `set_id` (checked against its id by core.prompts)."""
    bucket = os.environ.get("KNORIA_ARTIFACT_BUCKET", "")
    if not bucket:
        raise LookupError(f"no KNORIA_ARTIFACT_BUCKET to read prompt set {set_id} from")
    response = boto3.client("s3").get_object(Bucket=bucket, Key=prompts.key(set_id))
    body: bytes = response["Body"].read()
    return body


def read_activation() -> prompts.Activation | None:
    """The set applied on the prompt screen, if any."""
    table = os.environ.get("KNORIA_TABLE_NAME", "")
    if not table:
        return None
    item = (
        boto3.resource("dynamodb")
        .Table(table)
        .get_item(Key={"PK": PK, "SK": ACTIVE}, ConsistentRead=True)
        .get("Item")
    )
    if not item or not item.get("set_id"):
        return None
    return prompts.Activation(set_id=str(item["set_id"]), base=str(item.get("base", "")))


def install() -> None:
    prompts.install_reader(read_set)
    prompts.install_activation(read_activation)


class PromptStore:
    """The prompt screen's writes: a set stored by its content, and the set applied."""

    def __init__(self, bucket: str, table_name: str) -> None:
        self._bucket = bucket
        self._s3 = boto3.client("s3")
        self._table = boto3.resource("dynamodb").Table(table_name)

    def store(self, texts: dict[str, str]) -> str:
        """The set's id, its bytes stored once (a set is never written over)."""
        found = prompts.set_id(texts)
        try:
            self._s3.put_object(
                Bucket=self._bucket,
                Key=prompts.key(found),
                Body=prompts.encoded(texts),
                ContentType="application/json; charset=utf-8",
                IfNoneMatch="*",
            )
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code")
            if code not in ("PreconditionFailed", "ConditionalRequestConflict"):
                raise
        return found

    def active(self) -> dict[str, Any]:
        item = self._table.get_item(Key={"PK": PK, "SK": ACTIVE}, ConsistentRead=True).get("Item")
        return dict(item) if item else {}

    def apply(self, set_id: str, base: str, by: str, revision: int) -> dict[str, Any]:
        """Apply `set_id` over the deployment pinned to `base`, if the application the
        person saw (`revision`, 0 for none) is still the current one."""
        at = datetime.now(UTC).isoformat(timespec="seconds")
        previous = self.active()
        item = {
            "PK": PK,
            "SK": ACTIVE,
            "set_id": set_id,
            "base": base,
            "by": by,
            "at": at,
            "previous": str(previous.get("set_id", "")),
            "revision": revision + 1,
        }
        try:
            self._table.put_item(
                Item=item,
                ConditionExpression=(
                    "attribute_not_exists(PK)" if revision == 0 else "revision = :seen"
                ),
                **({} if revision == 0 else {"ExpressionAttributeValues": {":seen": revision}}),
            )
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise Conflict from error
            raise
        self._table.put_item(
            Item={**item, "SK": f"{APPLIED}{at}#{secrets.token_hex(4)}"},
        )
        prompts.forget_activation()
        return item

    def applied(self, limit: int = 20) -> list[dict[str, Any]]:
        """The latest applications, newest first."""
        response = self._table.query(
            KeyConditionExpression="PK = :pk AND begins_with(SK, :applied)",
            ExpressionAttributeValues={":pk": PK, ":applied": APPLIED},
            ScanIndexForward=False,
            Limit=limit,
            ConsistentRead=True,
        )
        return [dict(item) for item in response.get("Items", [])]
