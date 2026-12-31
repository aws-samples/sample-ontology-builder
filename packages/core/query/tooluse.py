"""A model's tool input as it was meant: a list or object it wrote as JSON text inside a
field (`{"probes": "{\"probes\": [...]}"}`) read as that list or object."""

import json
from typing import Any


def _shapes(schema: Any, root: dict[str, Any]) -> list[dict[str, Any]]:
    """The plain schemas `schema` stands for: the one it refers to, each of its alternatives."""
    if not isinstance(schema, dict):
        return []
    if isinstance(ref := schema.get("$ref"), str):
        return _shapes((root.get("$defs") or {}).get(ref.removeprefix("#/$defs/")), root)
    if options := [*(schema.get("anyOf") or []), *(schema.get("oneOf") or [])]:
        return [shape for option in options for shape in _shapes(option, root)]
    return [schema]


def _declares(shape: dict[str, Any]) -> set[str]:
    """The JSON types a schema takes; one that says none may take a text."""
    kind = shape.get("type")
    return {kind} if isinstance(kind, str) else set(kind or ["string"])


def _is(value: Any) -> set[str]:
    """The JSON types `value` is of."""
    if value is None:
        return {"null"}
    if isinstance(value, bool):
        return {"boolean"}
    if isinstance(value, int):
        return {"integer", "number"}
    kinds = {float: "number", str: "string", list: "array", dict: "object"}
    return {kinds[type(value)]} if type(value) in kinds else set()


def as_declared(value: Any, schema: Any, root: dict[str, Any] | None = None) -> Any:
    """`value` with every field that `schema` declares to be no text, and that was written as
    JSON text, read as JSON: a list of sections sent as one string, a flag sent as "false".
    Whatever may be a text stays as written, a text that looks like a list too; and so does a
    text that is not JSON or not of a type declared, for the caller's own check to refuse."""
    root = schema if root is None and isinstance(schema, dict) else root or {}
    shapes = _shapes(schema, root)
    if isinstance(value, str) and shapes and not any("string" in _declares(s) for s in shapes):
        try:
            read = json.loads(value)
        except ValueError:
            return value
        if not any(_is(read) & _declares(shape) for shape in shapes):
            return value
        value = read
    fitting = [shape for shape in shapes if _is(value) & _declares(shape)]
    if len(fitting) != 1:
        return value
    if isinstance(value, list):
        return [as_declared(item, fitting[0].get("items"), root) for item in value]
    if isinstance(value, dict):
        fields = fitting[0].get("properties") or {}
        return {key: as_declared(item, fields.get(key), root) for key, item in value.items()}
    return value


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
