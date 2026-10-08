"""A model's tool input as it was meant: a list or object it wrote as JSON text inside a
field (`{"probes": "{\"probes\": [...]}"}`) read as that list or object."""

import json
from typing import Any


def decoded(value: Any) -> Any:
    """`value` with every field written as JSON text read as JSON, and a field that holds
    an object of the same one field (`{"probes": {"probes": [...]}}`) read as its inside."""
    if isinstance(value, str) and value.strip()[:1] in {"{", "["}:
        try:
            value = json.loads(value)
        except ValueError:
            return value
    if isinstance(value, list):
        return [decoded(v) for v in value]
    if isinstance(value, dict):
        out = {}
        for key, inner in value.items():
            inner = decoded(inner)
            if isinstance(inner, dict) and set(inner) == {key}:
                inner = inner[key]
            out[key] = inner
        return out
    return value
