"""Literal descriptions of observed paths in structured column dictionaries."""

import json
from collections.abc import Sequence
from typing import Any

from core.analysis.json_text import JsonField


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("duplicate dictionary key")
    return found


def field_dictionary(text: str) -> tuple[dict[str, Any], bool] | None:
    """The literal field map and whether it uses JSON Schema's property descriptions."""
    if not text.lstrip().startswith("{"):
        return None
    try:
        document = json.loads(text, object_pairs_hook=_unique)
    except ValueError, RecursionError:
        return None
    if not isinstance(document, dict):
        return None
    if isinstance(document.get("fields_meaning"), dict) and "properties" not in document:
        return document["fields_meaning"], False
    if isinstance(document.get("properties"), dict) and "fields_meaning" not in document:
        return document, True
    return None


def field_descriptions(text: str, fields: Sequence[JsonField]) -> dict[str, str]:
    """Read named object properties only, matching each measured path key for key.

    A JSON Schema's properties carry descriptions. An explicit fields_meaning map
    nests by the literal keys and has text at its leaves. Neither format assigns a
    meaning to an array position, parses a string as JSON, or dereferences a URL.
    """
    reading = field_dictionary(text)
    if reading is None:
        return {}
    root, schema = reading
    result = {}
    for field in fields:
        node = root
        for key in field.path:
            if not isinstance(key, str) or not isinstance(node, dict):
                break
            if schema and node.get("type", "object") != "object":
                break
            properties = node.get("properties") if schema else node
            if not isinstance(properties, dict) or key not in properties:
                break
            node = properties[key]
        else:
            if schema and not isinstance(node, dict):
                continue
            words = node.get("description") if schema else node
            if isinstance(words, str) and words.strip() and field.kind != "array":
                result[field.name] = words.strip()
    return result
