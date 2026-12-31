"""Where a request's cache points go beside the catalog's own (trim.Fitted.blocks): after what the
question says, and, opt-in for the second cache experiment, before the catalog's dated fields."""

import json
from typing import Any


def said_once(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A question's `messages` with a cache point after the last. A request sent back begins
    with all that is before it (the rules, the catalog, the tables chosen for the question, its
    own words), letter for letter, and reads it from the cache; the words sent are the same.
    Written at 1.25 times its input and read at a tenth, it is worth its price where a hundred
    first requests are read again more than 28 times: the QuerySpec's were 48 times, the Direct
    path's 45 (324 turns of business questions, 2026-12-31). The SPARQL writer's were 8 times:
    it has none. It saves what a request costs and not how long it takes: the model read 47,000
    tokens in 1.6 s either way, and wrote them to the cache in no more."""
    *before, last = messages
    return [*before, {**last, "content": [*last["content"], {"cachePoint": {"type": "default"}}]}]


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
