"""Compare catalog encodings offline, publishing only hashes and size measurements.

    python scripts/catalog_request_sizes.py SNAPSHOT.json ... --out summary.json

All variants use the current system prompt, schema and question. The legacy variant
isolates the former join encoding; it is not a complete historical HEAD request.
"""

import argparse
import copy
import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any

from core.bedrock import READING_ANSWER_TOKENS
from core.knowledge.model import STORED, KnowledgeSnapshot
from core.query import intent
from core.query.context import ContextTooLarge, estimated_tokens, prompt_text
from core.query.trim import TARGET_TOKENS
from core.untrusted import BLOCK

VARIANTS = ("long_object", "compact_object", "legacy_strings", "alias_ids_only")
QUESTION = "Summarize the available records."
DAY = date(2026, 11, 5)
MODEL = "global.anthropic.claude-sonnet-5-5"


def transform(catalog: dict[str, Any], variant: str) -> dict[str, Any]:
    body = copy.deepcopy(catalog)
    if variant == "long_object":
        for join in body["joins"]:
            join.setdefault("parent_conditions", [])
    elif variant == "legacy_strings":
        body["joins"] = sorted({f"{j['child']} -> {j['parent']}" for j in body["joins"]})
    elif variant == "alias_ids_only":
        for index, join in enumerate(body["joins"]):
            join["id"] = f"j{index}"
            join.setdefault("parent_conditions", [])
    return body


def rendered(snapshot: KnowledgeSnapshot, body: dict[str, Any], variant: str) -> dict[str, Any]:
    serialized = json.dumps(
        body, ensure_ascii=False, separators=(",", ":") if variant == "compact_object" else None
    )
    return {
        "modelId": MODEL,
        "system": [
            {"text": intent.system_for(snapshot)},
            BLOCK,
            {"text": "CATALOG " + serialized},
            {"cachePoint": {"type": "default"}},
        ],
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "text": json.dumps(
                            intent.question_payload(QUESTION, snapshot, DAY), ensure_ascii=False
                        )
                    }
                ],
            }
        ],
        "toolConfig": {
            "tools": [intent.tool_spec(snapshot)],
            "toolChoice": {"tool": {"name": "record_query"}},
        },
        "inferenceConfig": {"maxTokens": READING_ANSWER_TOKENS},
    }


def metrics(request: dict[str, Any]) -> dict[str, Any]:
    text = prompt_text(request)
    estimate = estimated_tokens(text)
    return {
        "request_bytes": len(json.dumps(request, ensure_ascii=False).encode()),
        "prompt_characters": len(text),
        "estimated_tokens": estimate,
        "within_context_budget": estimate <= TARGET_TOKENS,
    }


def measure(snapshot: KnowledgeSnapshot) -> dict[str, Any]:
    catalog = intent.catalog(snapshot, alike_grouped=False)
    values = {
        variant: metrics(rendered(snapshot, transform(catalog, variant), variant))
        for variant in VARIANTS
    }
    before = values["long_object"]["request_bytes"]
    after = values["compact_object"]["request_bytes"]

    class Capture:
        request: dict[str, Any]

        def converse(self, **request: Any) -> dict[str, Any]:
            self.request = request
            return {
                "output": {
                    "message": {
                        "content": [
                            {
                                "toolUse": {
                                    "input": {
                                        "answerable": False,
                                        "chat": "Hello",
                                        "records_from": None,
                                    }
                                }
                            }
                        ]
                    }
                }
            }

    capture = Capture()
    try:
        intent.to_spec(QUESTION, snapshot, capture, MODEL, DAY)
        fitted = metrics(capture.request)
    except ContextTooLarge as error:
        fitted = {"refused": error.code, "estimated_tokens": error.tokens, "budget": error.budget}
    return {
        "snapshot_hash": hashlib.sha256(snapshot.model_dump_json().encode()).hexdigest(),
        "tables": len(snapshot.tables),
        "joins": len(snapshot.joins),
        "unfitted_format_comparison": values,
        "saved_bytes": before - after,
        "saved_percent": round(100 * (before - after) / before, 2),
        "current_fitted_request": fitted,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshots", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = []
    for path in args.snapshots:
        raw = json.loads(path.read_text())
        snapshot = KnowledgeSnapshot.model_validate(raw.get("snapshot", raw), context=STORED)
        rows.append(measure(snapshot))
    report = {
        "live_calls": 0,
        "comparison": "Same current system, schema and question; catalog encoding only",
        "chosen": "real join IDs, compact catalog JSON, omit empty parent_conditions",
        "limitations": [
            "Token estimates are not observed provider usage.",
            "Unfitted requests above budget are measured but never sent.",
            "legacy_strings is the old join representation, not a full HEAD request.",
        ],
        "rows": rows,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f"Measured {len(rows)} snapshots offline; no source names or contents were published.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
