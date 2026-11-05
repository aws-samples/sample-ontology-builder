"""Compare exact rankings and warm search preparation against a local git revision.

Synthetic fixture only by default. No model, SQL or network calls. Millisecond
microbenchmarks do not estimate end-to-end response latency.
"""

import argparse
import hashlib
import importlib.util
import json
import statistics
import subprocess
import sys
import tempfile
import time
from functools import partial
from pathlib import Path
from typing import Any

from scale_clone import clone

from core.query import linking

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "packages/core/query/linking.py"


def elapsed(function: Any, repeats: int) -> float:
    samples = []
    for _ in range(repeats):
        start = time.perf_counter()
        function()
        samples.append((time.perf_counter() - start) * 1000)
    return round(statistics.median(samples), 5)


def benchmark(base: Any, source: str, groups: list[int], repeats: int) -> list[dict[str, Any]]:
    rows = []
    queries = [
        "출발 공항별 지연 비율",
        "도착 공항별 항공편",
        "Flight count",
        "遅延率",
        "unmatched",
    ]
    for group in groups:
        snapshot = clone(source, group, "foreign", shuffled=True)

        def cold(module: Any, snapshot: Any = snapshot) -> None:
            module._index.cache_clear()
            module.index_for(snapshot).rank(queries[0])

        cold_before = elapsed(partial(cold, base), repeats)
        cold_after = elapsed(partial(cold, linking), repeats)
        before, after = base.index_for(snapshot), linking.index_for(snapshot)
        equal = all(before.rank(q) == after.rank(q) for q in queries)
        if not equal:
            raise ValueError("Ranking or score regression")
        rows.append(
            {
                "tables": len(snapshot.tables),
                "scores_and_order_identical": equal,
                "cold_prepare_and_first_rank_before_ms": cold_before,
                "cold_prepare_and_first_rank_after_ms": cold_after,
                "warm_prepare_before_ms": elapsed(partial(base.index_for, snapshot), repeats),
                "warm_prepare_after_ms": elapsed(partial(linking.index_for, snapshot), repeats),
                "five_ranks_before_ms": elapsed(
                    lambda current=before: [current.rank(q) for q in queries], repeats
                ),
                "five_ranks_after_ms": elapsed(
                    lambda current=after: [current.rank(q) for q in queries], repeats
                ),
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="HEAD")
    parser.add_argument(
        "--snapshot",
        type=Path,
        default=ROOT / "scripts/tests/fixtures/review_prompt_ab/snapshot.json",
    )
    parser.add_argument("--groups", nargs="+", type=int, default=[1, 50, 250])
    parser.add_argument("--repeats", type=int, default=21)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.repeats < 1 or any(group < 1 for group in args.groups):
        parser.error("groups and repeats must be positive")
    baseline = subprocess.check_output(
        ["git", "show", "--no-ext-diff", "--end-of-options", f"{args.base}:{SOURCE}"],
        cwd=ROOT,
        text=True,
    )
    with tempfile.TemporaryDirectory(prefix="knoria-search-bench-") as directory:
        module_path = Path(directory) / "baseline.py"
        module_path.write_text(baseline)
        specification = importlib.util.spec_from_file_location("search_bench_baseline", module_path)
        assert specification and specification.loader
        module = importlib.util.module_from_spec(specification)
        sys.modules[specification.name] = module
        specification.loader.exec_module(module)
        source = args.snapshot.read_text()
        result = {
            "schema": 1,
            "baseline_sha256": hashlib.sha256(baseline.encode()).hexdigest(),
            "current_sha256": hashlib.sha256((ROOT / SOURCE).read_bytes()).hexdigest(),
            "snapshot_sha256": hashlib.sha256(source.encode()).hexdigest(),
            "repeats": args.repeats,
            "rows": benchmark(module, source, args.groups, args.repeats),
            "limitations": [
                "Local CPU cold-cache/warm microbenchmark; "
                "not process startup or whole-question latency.",
                "Synthetic cloned fixture, five fixed queries; concurrent load is not controlled.",
                "Scores are compared in one interpreter; cross-process floating-point "
                "roundoff can differ with query-term hash order.",
            ],
        }
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"sizes": len(result["rows"]), "exact_equivalence": True}))


if __name__ == "__main__":
    main()
