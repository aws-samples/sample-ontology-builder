"""Summarize local Ontop log exports; never starts engines or calls production."""

import argparse
import json
from itertools import pairwise
from math import ceil
from pathlib import Path
from typing import Any


def report(lines: list[str]) -> dict[str, Any]:
    events = []
    for line in lines:
        try:
            value = json.loads(line[line.index("{") :])
        except ValueError, json.JSONDecodeError:
            continue
        if isinstance(value, dict) and str(value.get("event", "")).startswith("ontop."):
            events.append(value)

    def percentile(values: list[float], fraction: float) -> float | None:
        return sorted(values)[max(0, ceil(len(values) * fraction) - 1)] if values else None

    observed = [item for item in events if item["event"] == "ontop.request"]
    # Older exports have no phase. Preparation is not a translation and must not
    # inflate either translation latency or the count of cold user requests.
    requests = [item for item in observed if item.get("phase", "translate") == "translate"]
    preparations = [item for item in observed if item.get("phase") == "prepare"]
    starts = [float(item["seconds"]) for item in events if item["event"] == "ontop.start"]
    rss = [float(item["rss_bytes"]) for item in events if item.get("rss_bytes") is not None]
    waits = [float(item["wait_seconds"]) for item in requests]
    warm = [float(item["seconds"]) for item in requests if not item["cold"]]
    switches = sum(a["project"] != b["project"] for a, b in pairwise(requests))
    return {
        "requests": len(requests),
        "legacy_requests": sum("phase" not in item for item in requests),
        "preparations": len(preparations),
        "unknown_phase_requests": len(observed) - len(requests) - len(preparations),
        "starts": len(starts),
        "busy": sum(item["event"] == "ontop.busy" for item in events),
        "engine_evictions": sum(item["event"] == "ontop.eviction" for item in events),
        "cold_requests": sum(bool(item["cold"]) for item in requests),
        "project_switches": switches,
        "start_p50_seconds": percentile(starts, 0.5),
        "start_p95_seconds": percentile(starts, 0.95),
        "acquire_p95_seconds": percentile(waits, 0.95),
        "warm_request_p95_seconds": percentile(warm, 0.95),
        "preparation_p95_seconds": percentile(
            [float(item["wait_seconds"]) + float(item["seconds"]) for item in preparations],
            0.95,
        ),
        "max_observed_rss_bytes": max(rss) if rss else None,
        "note": (
            "Observed completed request timings and process RSS. Preparation is counted "
            "separately; phase-less legacy cold flags described a first request, not "
            "confirmed repository readiness. No runtime changes are made by this report."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", type=Path)
    args = parser.parse_args()
    print(json.dumps(report(args.logs.read_text().splitlines()), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
