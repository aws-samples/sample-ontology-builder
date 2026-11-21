"""Render a pinned original into a PDF under the same document's content version.

The renderer holds no access to the documents: the worker gives it a link to read this one
original (its version) and links to write its rendering, each signed for this object
alone and for minutes. The converter it runs parses untrusted files; whatever it could
read of this process holds nothing beyond this one document.
"""

import os
import re
import tempfile
import urllib.request
from pathlib import Path

from convert import MAX_BYTES, convert

MODERN = {
    ".doc": (".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ".ppt": (
        ".pptx",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ),
    ".xls": (".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
}
SIGNED = re.compile(r"https://[A-Za-z0-9.-]+\.amazonaws\.com/")


def _link(event, name):
    url = event.get(name, "")
    if not isinstance(url, str) or not SIGNED.match(url):
        raise ValueError(f"{name} is not a signed S3 link")
    return url


def _read(url):
    with urllib.request.urlopen(url, timeout=60) as response:  # nosec B310 - a signed S3 https link (_link)
        body = response.read(MAX_BYTES + 1)
    if not 0 < len(body) <= MAX_BYTES:
        raise ValueError("Office document exceeds conversion size limit")
    return body


def _write(url, body, media_type):
    request = urllib.request.Request(  # nosec B310 - a signed S3 https link (_link)
        url, data=body, method="PUT", headers={"Content-Type": media_type}
    )
    with urllib.request.urlopen(request, timeout=60) as response:  # nosec B310
        if response.status not in (200, 204):
            raise ValueError("The rendering could not be stored")


def handler(event, _context):
    suffix = event["suffix"]
    if suffix not in {".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx"}:
        raise ValueError("Unsupported Office format")
    source_url, rendered_url = _link(event, "source_url"), _link(event, "rendered_url")
    converted_url = _link(event, "converted_url") if suffix in MODERN else ""
    with tempfile.TemporaryDirectory(prefix="document-render-") as directory:
        source = Path(directory) / ("source" + suffix)
        output = Path(directory) / "rendered.pdf"
        source.write_bytes(_read(source_url))
        convert(source, output)
        _write(rendered_url, output.read_bytes(), "application/pdf")
        result = {
            "reader": (
                os.environ.get("KNORIA_RENDERER_VERSION", "local")
                + "|"
                + Path(__file__).with_name("renderer-version.txt").read_text().strip()
            ),
        }
        if suffix in MODERN:
            native = output.with_suffix(MODERN[suffix][0])
            if not native.is_file() or not 0 < native.stat().st_size <= MAX_BYTES:
                raise ValueError("Native Office conversion is missing or too large")
            _write(converted_url, native.read_bytes(), MODERN[suffix][1])
            result.update({"native": True, "native_media_type": MODERN[suffix][1]})
        return result
