"""Lossless separation of dated catalog fields, opt-in for the second cache experiment."""

import json
from typing import Any


def separate(text: str) -> tuple[str, str]:
    start = text.find("{")
    if start < 0:
        return text, ""
    try:
        body = json.loads(text[start:])
    except ValueError:
        return text, ""
    if not isinstance(body, dict) or not isinstance(body.get("tables"), list):
        return text, ""
    changes: list[dict[str, Any]] = []
    for index, table in enumerate(body["tables"]):
        fields = {}
        for name in ("newest_data", "newest"):
            if name in table:
                fields[name] = table.pop(name)
        partition = table.get("partition")
        if isinstance(partition, dict):
            dated = {key: partition.pop(key) for key in ("first", "newest") if key in partition}
            if dated:
                fields["partition"] = dated
        if fields:
            changes.append({"index": index, "table": table.get("table"), "fields": fields})
    if not changes:
        return text, ""
    return (
        text[:start] + json.dumps(body, ensure_ascii=False),
        "CURRENT CATALOG DATA: merge these fields into the tables at the given indexes. "
        "They are the authoritative current values; absent fields in the catalog above "
        "were moved here, not removed. Merge partition fields with their existing key. "
        + json.dumps(changes, ensure_ascii=False),
    )
