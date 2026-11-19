"""Prompt sets in the artifact bucket (core/prompts): one stored from a folder of prompt
files (the repository's, or a candidate's copy of it), and the sets stored listed.

    knoria_ops prompts-push [--from FOLDER]   # prints the set's id
    knoria_ops prompts-list

A set is stored once under its content's hash and never rewritten: pushing the same files
again stores nothing. A deploy pins the id it pushed (scripts/release/deploy-release.sh);
an evaluation runs another by its id (the run's `prompt_set`).
"""

import argparse
import sys
from pathlib import Path
from typing import Any

from ops import Commands


def add(commands: Commands) -> None:
    push = commands.add_parser("prompts-push", help="store a prompt set; prints its id")
    push.add_argument(
        "--from",
        dest="folder",
        type=Path,
        help="a folder laid out as packages/core/prompts (default: the repository's)",
    )
    push.set_defaults(handler=push_set)
    listed = commands.add_parser("prompts-list", help="the prompt sets stored")
    listed.set_defaults(handler=list_sets)


def _bucket() -> tuple[Any, str]:
    import boto3
    from knoria_ops import deployed_settings

    return boto3.client("s3"), deployed_settings().artifact_bucket


def stored(s3: Any, bucket: str, set_id: str) -> bool:
    from botocore.exceptions import ClientError

    from core.prompts import key

    try:
        s3.head_object(Bucket=bucket, Key=key(set_id))
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
            return False
        raise
    return True


def push(s3: Any, bucket: str, folder: Path | None) -> str:
    from core.prompts import FOLDER, encoded, key, read_folder, set_id

    texts = read_folder(folder or FOLDER)
    if not texts:
        raise SystemExit(f"no prompt files under {folder or FOLDER}")
    found = set_id(texts)
    if not stored(s3, bucket, found):
        s3.put_object(
            Bucket=bucket,
            Key=key(found),
            Body=encoded(texts),
            ContentType="application/json; charset=utf-8",
            # A set never changes after it is stored: a write over one would not be its id.
            IfNoneMatch="*",
        )
    return found


def push_set(args: argparse.Namespace) -> None:
    s3, bucket = _bucket()
    found = push(s3, bucket, args.folder)
    print(found)
    print(f"stored s3://{bucket}/prompts/sets/{found}.json", file=sys.stderr)


def list_sets(_args: argparse.Namespace) -> None:
    from core.prompts import PREFIX

    s3, bucket = _bucket()
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=PREFIX)
    for page in pages:
        for item in page.get("Contents", []):
            name = item["Key"].removeprefix(PREFIX).removesuffix(".json")
            print(item["LastModified"].isoformat(timespec="seconds"), item["Size"], name)
