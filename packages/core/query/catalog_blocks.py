"""Lossless JSON compaction at the intent prompt boundary."""

import json
from typing import Any

_MARKER = "CATALOG "


def compact_catalog_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep cache boundaries and prose, compacting only a complete catalog JSON body.

    Fitted catalogs stay conservative when estimating their size. This also handles
    the stable-cache split, which may serialize the same catalog with spaces again.
    """
    found = []
    for block in blocks:
        text = block.get("text")
        if not isinstance(text, str):
            found.append(block)
            continue
        at = 0 if text.startswith(_MARKER) else text.rfind("\n" + _MARKER) + 1
        if not text[at:].startswith(_MARKER):
            found.append(block)
            continue
        start = at + len(_MARKER)
        try:
            catalog = json.loads(text[start:])
        except ValueError:
            found.append(block)
            continue
        if not isinstance(catalog, dict) or not isinstance(catalog.get("tables"), list):
            found.append(block)
            continue
        packed = json.dumps(catalog, ensure_ascii=False, separators=(",", ":"))
        found.append({**block, "text": text[:start] + packed})
    return found
