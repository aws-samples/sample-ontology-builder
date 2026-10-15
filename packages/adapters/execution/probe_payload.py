"""Lossless transport of large current Glue inventories across Lambda's response limit."""

import base64
import gzip
import hashlib
import io
import json
from typing import Any

FORMAT = "probe-inventory-gzip-v1"
PLAIN_LIMIT = 2_000_000
WIRE_LIMIT = 5_500_000
RAW_LIMIT = 128 * 1024 * 1024


def pack_inventory(value: dict[str, Any]) -> dict[str, Any]:
    raw = json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode()
    if len(raw) <= PLAIN_LIMIT:
        return value
    if len(raw) > RAW_LIMIT:
        raise ValueError("Inventory exceeds the decoded size limit; request fewer tables")
    encoded = base64.b64encode(gzip.compress(raw, mtime=0)).decode("ascii")
    if len(encoded) > WIRE_LIMIT:
        raise ValueError("Compressed inventory exceeds the response limit; request fewer tables")
    return {
        "wire_format": FORMAT,
        "raw_bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "inventory_gzip": encoded,
    }


def unpack_inventory(value: dict[str, Any]) -> dict[str, Any]:
    if "wire_format" not in value:
        return value
    if value["wire_format"] != FORMAT:
        raise ValueError("Unsupported inventory transport format")
    size, encoded = value.get("raw_bytes"), value.get("inventory_gzip")
    if (
        type(size) is not int
        or not 0 < size <= RAW_LIMIT
        or not isinstance(encoded, str)
        or len(encoded) > WIRE_LIMIT
    ):
        raise ValueError("Invalid inventory transport size")
    with gzip.GzipFile(fileobj=io.BytesIO(base64.b64decode(encoded, validate=True))) as stream:
        raw = stream.read(RAW_LIMIT + 1)
    if len(raw) != size or hashlib.sha256(raw).hexdigest() != value.get("sha256"):
        raise ValueError("Inventory transport checksum or size mismatch")
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError("Inventory transport must contain an object")
    return result
