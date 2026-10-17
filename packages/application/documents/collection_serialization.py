"""Immutable, bounded pages for collection lists; the conditional head holds only roots."""

import hashlib
import json
from collections.abc import Callable
from typing import Any

# Leave room for DynamoDB's keys/attributes while keeping existing inline records readable.
HEAD_BYTES = 400_000
PART_BYTES = 64_000


def encoded(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def digest(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()


def pack(value: dict[str, Any]) -> tuple[str, dict[str, str]]:
    body = encoded(value)
    if len(body.encode()) <= HEAD_BYTES:
        return body, {}
    head = dict(value)
    pages: dict[str, str] = {}
    roots = {}

    def page(value: dict[str, Any]) -> dict[str, Any]:
        content = encoded(value)
        if len(content.encode()) > PART_BYTES:
            raise ValueError("A collection list entry exceeds its page limit")
        key = digest(content)
        pages[key] = content
        return {"root": key, "count": value["count"]}

    for field, values in value.items():
        if not isinstance(values, list) or not values:
            continue
        children = []
        batch: list[Any] = []
        size = 100
        for item in values:
            item_size = len(encoded(item).encode()) + 1
            if batch and (size + item_size > PART_BYTES or len(batch) == 1000):
                children.append(page({"items": batch, "count": len(batch)}))
                batch, size = [], 100
            batch.append(item)
            size += item_size
        if batch:
            children.append(page({"items": batch, "count": len(batch)}))
        while len(children) > 1:
            children = [
                page(
                    {
                        "children": children[i : i + 128],
                        "count": sum(child["count"] for child in children[i : i + 128]),
                    }
                )
                for i in range(0, len(children), 128)
            ]
        roots[field] = children[0]
        # Old readers must fail on a paged list, not interpret it as empty membership.
        head[field] = None
    head["_parts"] = roots
    body = encoded(head)
    if len(body.encode()) > HEAD_BYTES:
        raise ValueError("Collection metadata exceeds its head limit")
    return body, pages


def unpack(body: str, read: Callable[[str], str]) -> str:
    value = json.loads(body)
    roots = value.pop("_parts", {})

    def members(pointer: dict[str, Any], depth: int = 0) -> list[Any]:
        key = pointer["root"]
        if (
            depth > 16
            or not isinstance(key, str)
            or len(key) != 64
            or any(c not in "0123456789abcdef" for c in key)
        ):
            raise ValueError("Invalid collection page reference")
        content = read(key)
        if digest(content) != key:
            raise ValueError("Collection page content changed")
        data = json.loads(content)
        result = data.get("items")
        if result is None:
            result = [item for child in data["children"] for item in members(child, depth + 1)]
        if (
            not isinstance(result, list)
            or len(result) != pointer["count"]
            or len(result) != data["count"]
        ):
            raise ValueError("Collection membership is incomplete")
        return result

    for field, pointer in roots.items():
        if field in value and value[field] is not None:
            raise ValueError("Conflicting collection membership")
        value[field] = members(pointer)
    return encoded(value)
