"""Immutable deployment grants; S3 failures never fall back to different permissions."""

import hashlib
import re
from functools import lru_cache
from urllib.parse import urlsplit

import boto3
from pydantic import TypeAdapter

from application.settings import Settings
from core.sources.athena_glue import AthenaGlueConfig, SourceUnreachable

RUNS_AS = {"_read": ("worker", "api")}

_GRANTS = TypeAdapter(dict[str, list[AthenaGlueConfig]])
_MAX_BYTES = 1024 * 1024


@lru_cache(maxsize=8)
def _read(reference: str) -> dict[str, list[AthenaGlueConfig]]:
    target = urlsplit(reference)
    if (
        target.scheme != "s3"
        or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", target.netloc)
        or not target.path.startswith("/")
        or len(target.path) < 2
        or target.query
        or not re.fullmatch(r"[0-9a-f]{64}", target.fragment)
    ):
        raise ValueError("Invalid immutable grants reference")
    response = boto3.client("s3").get_object(Bucket=target.netloc, Key=target.path[1:])
    stream = response["Body"]
    try:
        body = stream.read(_MAX_BYTES + 1)
    finally:
        stream.close()
    if len(body) > _MAX_BYTES or hashlib.sha256(body).hexdigest() != target.fragment:
        raise ValueError("Deployment grants do not match their reference")
    return _GRANTS.validate_json(body)


def connection_settings(settings: Settings) -> Settings:
    if not settings.current_account_connections_ref:
        return settings
    try:
        grants = _read(settings.current_account_connections_ref)
    except Exception as error:
        # Provider errors and validation errors can contain deployment/customer text.
        raise SourceUnreachable("현재 계정 연결의 접근 설정을 읽지 못했습니다.") from error
    return settings.model_copy(
        update={
            "current_account_connections": {
                project: [grant.model_copy(deep=True) for grant in items]
                for project, items in grants.items()
            }
        }
    )
