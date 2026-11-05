"""Publish a non-sensitive projection of a synthetic prompt A/B report.

The request audit contains only digests, counts, and source fingerprints captured
before and after measurement. No model or warehouse calls are made by this command.
"""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from prompt_ab import BAD, FIXTURE_CASES, MODEL, PATHS, limit


def usage_totals(records: list[dict[str, Any]]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for record in records:
        usage = record.get("model_response", {}).get("usage")
        if not isinstance(usage, dict):
            counts["unknown_usage_calls"] += 1
            continue
        counts["observed_usage_calls"] += 1
        for key in ("inputTokens", "cacheReadInputTokens", "cacheWriteInputTokens", "outputTokens"):
            counts[key] += int(usage.get(key, 0))
    counts["all_input_tokens"] = sum(
        counts[key] for key in ("inputTokens", "cacheReadInputTokens", "cacheWriteInputTokens")
    )
    return dict(counts)


def summarize(
    report_path: Path, audit_path: Path, cases_path: Path = FIXTURE_CASES
) -> dict[str, Any]:
    report = json.loads(report_path.read_text())
    audit = json.loads(audit_path.read_text())
    fixture = json.loads(cases_path.read_text())
    if report.get("partial") or report.get("verdict") not in {"OK", "WORSE"}:
        raise ValueError("Only complete measurements can receive a non-regression summary")
    if report["paths"] != ["intent"] or audit["changed_paths"] != ["intent"]:
        raise ValueError("This projection is for the default synthetic intent comparison")
    expected_ids = {case["id"] for case in fixture["questions"]}
    if set(report["answers"]) != {"base", "candidate"}:
        raise ValueError("Expected exactly two measurement sides")
    for records in report["answers"].values():
        if any(
            record.get("case") not in expected_ids
            or record.get("path") != "intent"
            or record.get("unasked")
            for record in records
        ):
            raise ValueError("Only completed runs of the default synthetic cases may be published")
    if report["digests"] != audit["request_digests"]["candidate"]:
        raise ValueError("The request audit does not match the measured requests")
    if hashlib.sha256(cases_path.read_bytes()).hexdigest() != audit["fixture_sha256"]["cases.json"]:
        raise ValueError("The case fixture no longer matches the measurement")
    if audit["core_sha256"]["candidate"] != audit["candidate_core_after_sha256"]:
        raise ValueError("The candidate source changed during measurement")
    bad = BAD["intent"]
    measured = report["measured"]["intent"]
    cases = []
    for case in fixture["questions"]:
        item: dict[str, Any] = {"case_id": case["id"], "sides": {}}
        for side in ("base", "candidate"):
            records = [r for r in report["answers"][side] if r["case"] == case["id"]]
            expected_runs = report["runs_per_case"]
            if len(records) != expected_runs or {r["run"] for r in records} != set(
                range(expected_runs)
            ):
                raise ValueError(f"Incomplete case coverage for {case['id']}")
            item["sides"][side] = {
                "runs": len(records),
                "flagged_runs": sum(any(r.get(metric, 0) for metric in bad) for r in records),
                "bad_metrics": {
                    metric: sum(int(r.get(metric, 0)) for r in records) for metric in bad
                },
            }
        cases.append(item)
    regressions = [
        {
            "case_id": item["case_id"],
            "metric": metric,
            "base": item["sides"]["base"]["bad_metrics"][metric],
            "candidate": item["sides"]["candidate"]["bad_metrics"][metric],
        }
        for item in cases
        for metric in bad
        if item["sides"]["candidate"]["bad_metrics"][metric]
        > item["sides"]["base"]["bad_metrics"][metric]
    ]
    return {
        "scope": (
            "Default synthetic intent non-regression A/B. Checks authored-spec structure, "
            "compilation, selected tables, and applicable time-shape expectations; "
            "does not execute SQL or grade numeric answers."
        ),
        "base_commit": report["base"],
        "candidate": "working tree",
        "candidate_dirty": report["dirty"],
        "source_report_basename": report_path.name,
        "source_report_sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
        "request_audit_basename": audit_path.name,
        "request_audit_sha256": hashlib.sha256(audit_path.read_bytes()).hexdigest(),
        "core_sha256": audit["core_sha256"],
        "candidate_core_unchanged_before_after": True,
        "source_stability": (
            "The base core was extracted from Git; the live candidate fingerprint "
            "was identical before and after the run."
        ),
        "fixture_sha256": audit["fixture_sha256"],
        "model": report.get("model", MODEL),
        "fixture_today": fixture["today"],
        "detected_changed_paths": audit["changed_paths"],
        "changed_request_sections": audit["changed_sections"],
        "measured_paths": report["paths"],
        "unchanged_unmeasured_paths": [path for path in PATHS if path not in report["paths"]],
        "request_digests": audit["request_digests"],
        "limits": audit["limits"],
        "case_count": len(cases),
        "runs_per_case_per_side": report["runs_per_case"],
        "calls": report["calls"],
        "unasked_calls": sum(
            bool(r.get("unasked")) for records in report["answers"].values() for r in records
        ),
        "seconds": report["seconds"],
        "estimated_cost_usd": {
            **report["spent"],
            "total": sum(report["spent"].values()),
            "basis": "Repository model list-price table; not an AWS invoice.",
        },
        "unknown_cost_bound_usd": report["unknown_usd"],
        "observed_tokens": {
            side: usage_totals(records) for side, records in report["answers"].items()
        },
        "verdict": report["verdict"],
        "verdict_reasons": report["reasons"],
        "flag_threshold_per_metric": limit(measured["runs"], report["share"]),
        "bad_metric_names": list(bad),
        "metrics": {"base": measured["base"], "candidate": measured["candidate"]},
        "choice_changes": {
            key: measured["choice"].get(key)
            for key in ("moved", "away", "toward", "away_questions", "moved_questions")
        },
        "case_results": cases,
        "case_metric_regressions": regressions,
        "limitations": [
            f"{len(cases)} distinct synthetic questions repeated {report['runs_per_case']} "
            "times per version, not independent customer cases.",
            "Prompt/schema and each version's core both participate; "
            "not an isolated prompt-only causal estimate.",
            "OK means no regression in recorded heuristic checks, "
            "not a statistical quality guarantee.",
            "No SQL execution or numeric-answer scoring; "
            "not a measure of customer execution accuracy.",
            "Runs without a gradeable time-shape gold (time_unjudged): "
            f"base {measured['base']['time_unjudged']}/{measured['runs']}, "
            f"candidate {measured['candidate']['time_unjudged']}/{measured['runs']}.",
            "Direct, SPARQL, review and interpretation requests were unchanged "
            "and were not sent to the model.",
            "Agent-chat and streaming implementation is outside these measured paths.",
        ],
        "commands": audit["commands"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--request-audit", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    summary = summarize(args.report, args.request_audit)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    print(
        f"{summary['verdict']}: {summary['calls']} calls, "
        f"{len(summary['case_metric_regressions'])} new case/metric failures"
    )


if __name__ == "__main__":
    main()
