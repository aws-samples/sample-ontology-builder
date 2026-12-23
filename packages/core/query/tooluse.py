"""A model's tool input as it was meant: a list or object it wrote as JSON text inside a
field (`{"probes": "{\"probes\": [...]}"}`) read as that list or object."""

import json
from typing import Any


def decoded(value: Any, *, overclosed: bool = False) -> Any:
    """`value` with every field written as JSON text read as JSON, and a field that holds
    an object of the same one field (`{"probes": {"probes": [...]}}`) read as its inside.
    `overclosed`: a text that is one whole value and closing brackets too many after it is
    that value, for a caller that holds what it reads to something else."""
    if isinstance(value, str) and value.strip()[:1] in {"{", "["}:
        written = value.strip()
        try:
            value = json.loads(written)
        except ValueError:
            if not overclosed:
                return value
            try:
                value, end = json.JSONDecoder().raw_decode(written)
            except ValueError:
                return value
            if written[end:].strip("]} \n\t"):
                return written
    if isinstance(value, list):
        return [decoded(v, overclosed=overclosed) for v in value]
    if isinstance(value, dict):
        out = {}
        for key, inner in value.items():
            inner = decoded(inner, overclosed=overclosed)
            if isinstance(inner, dict) and set(inner) == {key}:
                inner = inner[key]
            out[key] = inner
        return out
    return value
