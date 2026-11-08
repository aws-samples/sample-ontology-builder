"""Six-call, isolated 5-minute / 1-hour TTL probe over synthetic data, never SQL.

One first call, one immediate repeat, one after 310 idle seconds per TTL. A TTL's last
successful response starts its idle timer. Usage determines hits; elapsed time doesn't.
Both arms use detail checkpoints; only TTL differs. This script makes live model calls.
"""

import argparse
import copy
import json
import time
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from botocore.config import Config
from conversation_latency import ColdBudget
from model_account import as_profile
from model_budget import BudgetSpent, priced
from prompt_ab import FIXTURE_CASES, FIXTURE_SNAPSHOT, load_inputs, read_answer, request

from adapters.models.bedrock import model_client
from core.query.execution_policy import ExecutionPolicy, using_policy
from core.query.linking import Linked, linked, tier0


class LongBudget(ColdBudget):
    long_ttl = False

    def bound(self, request: dict[str, Any]) -> float:
        # Reserve twice the usual cold bound even for short TTL, before each call.
        return 2 * super().bound(request)

    def converse(self, **request: Any) -> Any:
        response = super().converse(**request)
        if self.long_ttl:
            # An upper estimate for long writes; provider usage includes actual TTL.
            price = priced(request["modelId"])
            self.spent += (
                response.get("usage", {}).get("cacheWriteInputTokens", 0)
                * max(0, 2 * price.input - price.write)
                / 1_000_000
            )
        return response


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", default="global.anthropic.claude-sonnet-5-5")
    parser.add_argument("--max-usd", type=float, default=1)
    args = parser.parse_args()
    as_profile()
    inputs = load_inputs(FIXTURE_SNAPSHOT, FIXTURE_CASES)
    inputs.snapshot = linked(
        inputs.snapshot,
        Linked(frozenset(t.id for t in inputs.snapshot.tables), tier0(inputs.snapshot), 24),
    )
    case = next(q for q in inputs.questions if q["id"] == "count_month")
    with using_policy(ExecutionPolicy(cache="detail")):
        template = request("direct", case, inputs)
    template["modelId"] = args.model
    namespace = uuid4().hex
    client = LongBudget(
        model_client(Config(read_timeout=120, retries={"total_max_attempts": 1})), args.max_usd
    )
    rows: list[dict[str, Any]] = []
    last: dict[str, float] = {}
    started = time.monotonic()

    def call(ttl: Literal["5m", "1h"], stage: str) -> None:
        if client.calls >= 6 or time.monotonic() - started > 900:
            raise BudgetSpent("six-call/900-second limit")
        body = copy.deepcopy(template)
        body["system"].insert(0, {"text": f"TTL experiment {namespace}/{ttl}"})
        client.long_ttl = ttl == "1h"
        began = time.monotonic()
        with using_policy(ExecutionPolicy(cache="detail", ttl=ttl)):
            response = client.converse(**body)
        now = time.monotonic()
        rows.append(
            {
                "ttl": ttl,
                "stage": stage,
                "elapsed_ms": (now - began) * 1000,
                "idle_seconds": began - last[ttl] if ttl in last else None,
                "usage": response.get("usage"),
                "grade": read_answer("direct", case, response, inputs, args.model),
            }
        )
        last[ttl] = now
        print(f"{ttl}/{stage}: recorded", flush=True)

    try:
        ttls: tuple[Literal["5m", "1h"], ...] = ("5m", "1h")
        for ttl in ttls:
            call(ttl, "first")
            call(ttl, "immediate")
        while time.monotonic() - max(last.values()) < 310:
            time.sleep(1)
        for ttl in ttls:
            call(ttl, "idle")
    finally:
        args.out.write_text(
            json.dumps(
                {
                    "experiment": "prompt_cache_ttl",
                    "cache_mode": "detail",
                    "model": args.model,
                    "rows": rows,
                    "estimated_upper_usd": client.spent,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
