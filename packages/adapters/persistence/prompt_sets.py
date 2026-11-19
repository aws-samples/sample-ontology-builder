"""Stored prompt sets read from the artifact bucket (core/prompts): installed as the
reader wherever a model client is made (adapters/models/bedrock), since a process that
asks a model is the one that reads the prompts it sends, and where a set is checked or
switched to before any client is made (an evaluation's start and its worker)."""

import os

import boto3

from core import prompts

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "read_set": ("answerer", "api", "steward", "worker"),
}


def read_set(set_id: str) -> bytes:
    """The stored bytes of the set `set_id` (checked against its id by core.prompts)."""
    bucket = os.environ.get("KNORIA_ARTIFACT_BUCKET", "")
    if not bucket:
        raise LookupError(f"no KNORIA_ARTIFACT_BUCKET to read prompt set {set_id} from")
    response = boto3.client("s3").get_object(Bucket=bucket, Key=prompts.key(set_id))
    body: bytes = response["Body"].read()
    return body


def install() -> None:
    prompts.install_reader(read_set)
