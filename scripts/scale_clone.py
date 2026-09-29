"""Synthetic knowledge at a size, for measuring the question paths at scale: a stored
snapshot's tables cloned G times, each clone renamed (db.table -> db.table__sK) with
everything that names it (metrics, joins, axes, domains, code lists, concepts' ids).

- product: a clone's metrics keep their names, as a warehouse with the same tables per
  product (game) has them; intent's `alike` grows as clones squared;
- distinct: a clone's metrics and labels are renamed, as unrelated tables would be;
  its words are the original's all the same, so a reader cannot tell them apart;
- foreign: a clone's words (labels, descriptions, synonyms, values, terms) are made
  other words, each Hangul run turned into another of the same length by the group, so
  that a clone is a table about something else of the same shape: what a warehouse of
  many unrelated tables asks of linking.

`shuffled`: the tables in an order that does not put the originals first, so that a
reader choosing among equals does not choose them by their place. A query over a clone
reads its original's rows once unclone() takes the suffix off its table names.
"""

import hashlib
import json
import random
import re
from typing import Any

from knoria_core.knowledge.model import KnowledgeSnapshot

_CLONE = re.compile(r"__s\d+(?=[\"'\s.,)`]|$)")


def unclone(sql: str) -> str:
    return _CLONE.sub("", sql)


def original(table_id: str) -> str:
    return re.sub(r"__s\d+$", "", table_id)


_HANGUL = re.compile(r"[가-힣]+")
# The fields whose words a person reads: what `foreign` turns into other words.
_WORDED = {"label", "description", "synonyms", "values", "meaning", "term", "grain"}


def _foreign(text: str, group: int) -> str:
    def other(run: re.Match[str]) -> str:
        digest = hashlib.sha256(f"{group}:{run.group(0)}".encode()).digest()
        return "".join(
            chr(0xAC00 + (digest[i % len(digest)] * 43 + i) % 11172)
            for i in range(len(run.group(0)))
        )

    return _HANGUL.sub(other, text)


def _reworded(value: object, group: int, worded: bool = False) -> object:
    if isinstance(value, str):
        return _foreign(value, group) if worded else value
    if isinstance(value, list):
        return [_reworded(v, group, worded) for v in value]
    if isinstance(value, dict):
        return {k: _reworded(v, group, worded or k in _WORDED) for k, v in value.items()}
    return value


def _suffixed(suffix: str) -> Any:
    return lambda m: m.group(1) + suffix


def clone(
    snapshot_json: str, groups: int, shape: str = "distinct", *, shuffled: bool = False
) -> KnowledgeSnapshot:
    base = json.loads(snapshot_json)
    ids = sorted({t["id"] for t in base["tables"]}, key=len, reverse=True)
    pattern = re.compile(r"(?<![\w.])(" + "|".join(map(re.escape, ids)) + r")(?![\w])")
    lists = (
        "tables",
        "joins",
        "shared_axes",
        "shared_domains",
        "unconfirmed_pairs",
        "code_domains",
        "metrics",
        "concept_relations",
    )
    merged: dict[str, list[Any]] = {k: [] for k in lists}
    concepts: dict[str, dict[str, Any]] = {}
    for g in range(groups):
        text = pattern.sub(_suffixed(f"__s{g}"), snapshot_json) if g else snapshot_json
        part = json.loads(text)
        if g and shape == "foreign":
            part = {k: _reworded(v, g) if k in (*lists, "terms") else v for k, v in part.items()}
        for t in part["tables"]:
            if g:
                t["name"] = f"{t['name']}__s{g}"
        for m in part["metrics"]:
            if g and shape == "distinct":
                m["name"] = f"{m['name']}_s{g}"
                m["label"] = f"{m['label']} {g}"
        for k in merged:
            merged[k] += part.get(k, [])
        for c in part.get("concepts", []):
            if c["name"] in concepts:
                held = concepts[c["name"]]
                held["identifiers"] = sorted(set(held["identifiers"]) | set(c["identifiers"]))
            else:
                concepts[c["name"]] = c
    if shuffled:
        random.Random(groups).shuffle(merged["tables"])
    out = {**base, **merged, "concepts": list(concepts.values())}
    return KnowledgeSnapshot.model_validate_json(json.dumps(out), context={"stored": True})
