"""Render a pinned original into a PDF under the same document's content version."""

import os
import re
import tempfile
from pathlib import Path

import boto3
from convert import MAX_BYTES, convert


def handler(event, _context):
    project, document = event["project_id"], event["document_id"]
    if not all(re.fullmatch(r"[A-Za-z0-9_-]{1,180}", value) for value in (project, document)):
        raise ValueError("Invalid document scope")
    prefix = f"projects/{project}/documents/{document}/"
    key = event["key"]
    if not key.startswith(prefix + "original/") or ".." in key.split("/"):
        raise ValueError("Original is outside document scope")
    version = event["content_version"]
    if type(version) is not int or version < 1:
        raise ValueError("Invalid content version")
    suffix = Path(key).suffix.lower()
    if suffix not in {".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx"}:
        raise ValueError("Unsupported Office format")
    bucket = os.environ["KNORIA_DOCUMENT_BUCKET"]
    client = boto3.client("s3")
    request = {"Bucket": bucket, "Key": key}
    if event.get("file_version"):
        request["VersionId"] = event["file_version"]
    found = client.get_object(**request)
    if not 0 < found["ContentLength"] <= MAX_BYTES:
        found["Body"].close()
        raise ValueError("Office document exceeds conversion size limit")
    with tempfile.TemporaryDirectory(prefix="document-render-") as directory:
        source = Path(directory) / ("source" + suffix)
        output = Path(directory) / "rendered.pdf"
        try:
            source.write_bytes(found["Body"].read(MAX_BYTES + 1))
        finally:
            found["Body"].close()
        convert(source, output)
        target = f"{prefix}content/v{version:04d}/rendered.pdf"
        client.put_object(
            Bucket=bucket, Key=target, Body=output.read_bytes(), ContentType="application/pdf"
        )
        result = {
            "key": target,
            "reader": (
                os.environ.get("KNORIA_RENDERER_VERSION", "local")
                + "|"
                + Path(__file__).with_name("renderer-version.txt").read_text().strip()
            ),
        }
        modern = {
            ".doc": (
                ".docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ),
            ".ppt": (
                ".pptx",
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            ),
            ".xls": (".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        }.get(suffix)
        if modern:
            native = output.with_suffix(modern[0])
            if not native.is_file() or not 0 < native.stat().st_size <= MAX_BYTES:
                raise ValueError("Native Office conversion is missing or too large")
            native_key = f"{prefix}content/v{version:04d}/converted{modern[0]}"
            client.put_object(
                Bucket=bucket,
                Key=native_key,
                Body=native.read_bytes(),
                ContentType=modern[1],
            )
            result.update({"native_key": native_key, "native_media_type": modern[1]})
        return result
