"""The files of whole results in the artifacts bucket, beside the questions they are of
(application.questions.full_result.FullResultFiles)."""

import re
from typing import IO
from urllib.parse import quote

import boto3
from botocore.config import Config

from adapters.persistence.project_deletion import S3Prefixes

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {"S3FullResultFiles": ("api", "worker")}

# What a header's plain filename may not hold: it is said whole beside it (RFC 6266).
_UNPLAIN = re.compile(r'[^\x20-\x7e]|["\\%/]')


def attachment(filename: str) -> str:
    """The header that has a browser save what it opens, as `filename`."""
    plain = _UNPLAIN.sub("_", filename)
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(filename, safe='')}"


class S3FullResultFiles:
    def __init__(self, bucket: str) -> None:
        self._bucket = bucket
        # Signed for the regional host, as the document store's.
        region = boto3.session.Session().region_name
        self._s3 = boto3.client(
            "s3",
            region_name=region,
            endpoint_url=f"https://s3.{region}.amazonaws.com",
            config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
        )

    def put(self, key: str, file: IO[bytes]) -> None:
        # In parts, read as they are sent: a file of a gigabyte is never held.
        kind = {"ContentType": "text/csv; charset=utf-8"}
        self._s3.upload_fileobj(file, self._bucket, key, ExtraArgs=kind)

    def address(self, key: str, filename: str, expires_s: int) -> str:
        url: str = self._s3.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self._bucket,
                "Key": key,
                "ResponseContentDisposition": attachment(filename),
                # A shared machine keeps no copy of it.
                "ResponseCacheControl": "private, no-store",
            },
            ExpiresIn=expires_s,
        )
        return url

    def delete_prefix(self, prefix: str) -> None:
        S3Prefixes(self._bucket, self._s3).delete_prefix(prefix)
