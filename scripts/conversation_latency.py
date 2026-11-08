"""Bounded, synthetic prompt-cache comparison; never executes warehouse SQL.

Compare baseline checkpoints with detail checkpoints (or the separate stable variant).
Distinct prefixes isolate arms. Usage, not a warm condition, determines cache hits.
Without --live, only request fingerprints are recorded; no latency samples are invented.
This first-prompt probe cannot establish whole-question latency or real-project accuracy.
"""

import argparse
import copy
import json
import math
import random
import subprocess
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from uuid import uuid4

from botocore.config import Config
from model_account import as_profile
from model_budget import Budgeted, BudgetSpent, priced
from prompt_ab import FIXTURE_CASES, FIXTURE_SNAPSHOT, load_inputs, read_answer, request

from adapters.models.bedrock import model_client
from core.query.context import estimated_tokens, prompt_text
from core.query.execution_policy import ExecutionPolicy, using_policy
from core.query.execution_trace import Trace, fingerprint, tracing
from core.query.linking import Linked, linked, tier0

ARMS = {
    "baseline": ExecutionPolicy(cache="baseline"),
    "detail": ExecutionPolicy(cache="detail"),
}


class ColdBudget(Budgeted):
    """Reserve a cold write even when the preceding request hit. No assumed cache hit."""

    def bound(self, request: dict[str, Any]) -> float:
        price = priced(request["modelId"])
        return (
            estimated_tokens(prompt_text(request)) * max(price.input, price.write) * 1.5
            + int(request.get("inferenceConfig", {}).get("maxTokens", 8000)) * price.output
        ) / 1_000_000


def percentile(values: list[float], quantile: float) -> float | None:
    return sorted(values)[max(0, math.ceil(len(values) * quantile) - 1)] if values else None


def summarize(rows: list[dict[str, Any]], arms: Iterable[str] = ARMS) -> dict[str, Any]:
    out = {}
    for arm in arms:
        found = [r for r in rows if r["arm"] == arm]
        usage = [r["usage"] for r in found if r.get("usage") is not None]
        tokens = {
            k: sum(u.get(k, 0) for u in usage)
            for k in (
                "inputTokens",
                "cacheReadInputTokens",
                "cacheWriteInputTokens",
                "outputTokens",
            )
        }
        total = sum(
            tokens[k] for k in ("inputTokens", "cacheReadInputTokens", "cacheWriteInputTokens")
        )
        out[arm] = {
            "calls": len(found),
            "usage_missing": len(found) - len(usage),
            "tokens": tokens,
            "cache_hit_calls": sum(u.get("cacheReadInputTokens", 0) > 0 for u in usage),
            "cache_read_token_share": tokens["cacheReadInputTokens"] / total if total else None,
            "p50_ms": percentile([r["elapsed_ms"] for r in found], 0.5),
            "p95_ms": percentile([r["elapsed_ms"] for r in found], 0.95),
            "invalid_or_uncompiled": sum(
                any(r.get("grade", {}).get(k) for k in ("invalid", "compile_error", "refused"))
                for r in found
            ),
        }
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-calls", type=int, default=12)
    parser.add_argument("--max-usd", type=float, default=5)
    parser.add_argument("--max-seconds", type=float, default=900)
    parser.add_argument("--seed", type=int, default=1729)
    parser.add_argument("--model", default="global.anthropic.claude-sonnet-5-5")
    parser.add_argument(
        "--stable",
        action="store_true",
        help="compare baseline with stable catalog checkpoints instead of detail",
    )
    args = parser.parse_args()
    policies = (
        {"baseline": ARMS["baseline"], "stable": ExecutionPolicy(cache="stable")}
        if args.stable
        else ARMS
    )
    inputs = load_inputs(FIXTURE_SNAPSHOT, FIXTURE_CASES)
    # Force the existing two-level catalog without adding any tables/content to it.
    inputs.snapshot = linked(
        inputs.snapshot,
        Linked(frozenset(t.id for t in inputs.snapshot.tables), tier0(inputs.snapshot), 24),
    )
    case = next(q for q in inputs.questions if q["id"] == "count_month")
    requests = {}
    for arm, policy in policies.items():
        with using_policy(policy):
            requests[arm] = {
                path: request(path, case, inputs) for path in ("intent", "direct", "sparql")
            }

    # Baseline/cache comparisons differ only in cache markers.
    def text(body: dict[str, Any]) -> dict[str, Any]:
        return body | {"system": [b for b in body["system"] if "cachePoint" not in b]}

    if not args.stable:
        assert all(
            text(requests["baseline"][p]) == text(requests["detail"][p])
            for p in requests["baseline"]
        )
    report: dict[str, Any] = {
        "schema": 2,
        "experiment": "prompt_cache",
        "mode": "live" if args.live else "dry_run",
        "arms": list(policies),
        "head": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "fixture_hash": fingerprint(json.loads(FIXTURE_SNAPSHOT.read_text())),
        "case": case["id"],
        "model": args.model,
        "seed": args.seed,
        "limits": {"calls": args.max_calls, "usd": args.max_usd, "seconds": args.max_seconds},
        "input_equivalence": not args.stable,
        "cache_mode": "stable" if args.stable else "detail",
        "request_fingerprints": {
            arm: {path: fingerprint(body) for path, body in bodies.items()}
            for arm, bodies in requests.items()
        },
        "planned_calls": min(args.max_calls, sum(len(paths) * 2 for paths in requests.values())),
        "rows": [],
        "limitations": [
            "Synthetic prompt validity probe; no production data or SQL execution.",
            "Only first prompts are compared, not conversation execution or flow speedup.",
            "Dry runs contain no model calls, usage or latency samples.",
            "Small sample p95 is descriptive, not a product SLO validation.",
            "TTL expiry and concurrent-user interference require a separate run.",
        ],
    }
    budget = None
    if args.live:
        as_profile()
        budget = ColdBudget(
            model_client(Config(read_timeout=120, retries={"total_max_attempts": 1})),
            args.max_usd,
        )
    started = time.monotonic()
    order = [(arm, path) for arm in policies for path in requests[arm]]
    random.Random(args.seed).shuffle(order)
    namespace = uuid4().hex
    try:
        for arm, path in order if budget is not None else ():
            for repeat in range(2):
                if len(report["rows"]) >= args.max_calls or time.monotonic() - started >= (
                    args.max_seconds
                ):
                    raise BudgetSpent("fixed call/time limit")
                body = copy.deepcopy(requests[arm][path])
                body["modelId"] = args.model
                body["system"].insert(
                    0, {"text": f"Synthetic experiment namespace {namespace}/{arm}/{path}"}
                )
                trace = Trace({"arm": arm, "path": path})
                began = time.monotonic()
                row = {"arm": arm, "path": path, "repeat": repeat}
                if budget is not None:
                    with using_policy(policies[arm]), tracing(trace):
                        response = budget.converse(**body)
                    row.update(
                        usage=response.get("usage"),
                        grade=read_answer(path, case, response, inputs, args.model),
                        trace=trace.payload(),
                    )
                row["elapsed_ms"] = (time.monotonic() - began) * 1000
                report["rows"].append(row)
                print(f"{arm}/{path}/{repeat}: recorded", flush=True)
    except BudgetSpent as error:
        report["stopped"] = str(error)
    finally:
        report["summary"] = summarize(report["rows"], policies)
        report["estimated_usd"] = budget.spent if budget else None
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
