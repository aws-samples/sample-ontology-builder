"""Write compact public summaries tied to the exact bytes of local full reports.

Existing reports can be summarized without rerunning their measurements:

    python scripts/evaluation_artifacts.py --kind compile-impact \
        --full docs/local/latency-compile-impact.full.json \
        --summary-out docs/evals/latency-compile-impact.json
"""

import argparse
import hashlib
import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

ReportKind = Literal["compile-impact", "real-gold-retrieval"]


def separate_paths(full: Path, summary: Path) -> None:
    if full.resolve() == summary.resolve() or (
        full.exists() and summary.exists() and full.samefile(summary)
    ):
        raise ValueError("Full report and summary must be different files")


def _select(value: dict[str, Any], keys: Sequence[str]) -> dict[str, Any]:
    return {key: value[key] for key in keys}


def summary(kind: ReportKind, payload: bytes) -> dict[str, Any]:
    report = json.loads(payload)
    if not isinstance(report, dict) or report.get("artifact_type") not in {
        None,
        f"{kind}-full",
    }:
        raise ValueError("Expected a full report, not a summary or another report kind")
    if kind == "compile-impact":
        if (
            report.get("schema_version") != 1
            or not isinstance(report.get("cases"), list)
            or not isinstance(report.get("excluded"), list)
        ):
            raise ValueError("Expected a version 1 full compile-impact report")
        if len(report["cases"]) != report["counts"]["unique_compile_inputs"]:
            raise ValueError("Full report case count does not match its summary")
        if len(report["excluded"]) != report["counts"]["unique_excluded_inputs"]:
            raise ValueError("Full report exclusion count does not match its summary")
        details = _select(
            report,
            (
                "measured_at_utc",
                "base_ref",
                "base_commit",
                "fingerprint_scope",
                "base_fingerprint",
                "current_fingerprint",
                "counts",
                "status_transitions",
                "behavior_transitions",
                "both_compiled_sql",
                "current_ambiguity_dispositions",
                "current_ambiguity_structural_causes",
                "method",
            ),
        )
        details["excluded_unique_inputs_by_reason"] = dict(
            sorted(Counter(row["excluded"] for row in report["excluded"]).items())
        )
    else:
        if report.get("schema") != 1 or not isinstance(report.get("cohorts"), list):
            raise ValueError("Expected a version 1 full real-gold-retrieval report")
        details = _select(
            report,
            (
                "execution",
                "reference_source",
                "manifest_sha256",
                "code_sha256",
                "most",
                "counts",
                "gold_authorship",
                "sql_extraction",
                "summary",
                "limitations",
            ),
        )
        cohorts = []
        tokens: dict[str, Counter[str]] = {}
        for cohort in report["cohorts"]:
            modes = cohort["modes"]
            for mode, result in modes.items():
                if not isinstance(result.get("rows"), list):
                    raise ValueError("Expected per-case rows in the full retrieval report")
                counts = tokens.setdefault(mode, Counter())
                for row in result["rows"]:
                    if row["fit"]:
                        counts[row["retriever"]] += row["catalog_tokens"]
            item = _select(
                cohort,
                ("snapshot_file_sha256", "gold_file_sha256", "tables", "counts", "gold_authorship"),
            )
            item["production_linking_needed"] = (
                modes["production"]["production_linking_needed"] if modes else None
            )
            cohorts.append(item)
        details["cohorts"] = cohorts
        details["fitted_catalog_tokens_total"] = {
            mode: dict(sorted(counts.items())) for mode, counts in sorted(tokens.items())
        }
    return {
        "artifact_type": f"{kind}-summary",
        "summary_schema_version": 1,
        "full_report": {
            "sha256": hashlib.sha256(payload).hexdigest(),
            "bytes": len(payload),
            "schema_version": 1,
        },
        **details,
    }


def _encoded(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def summarize_file(kind: ReportKind, full: Path, output: Path) -> dict[str, Any]:
    separate_paths(full, output)
    result = summary(kind, full.read_bytes())
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(_encoded(result))
    return result


def write_reports(
    kind: ReportKind, report: dict[str, Any], full: Path, output: Path
) -> dict[str, Any]:
    separate_paths(full, output)
    # Validate before writing either artifact; never turn a summary back into a full report.
    payload = _encoded(report)
    summary(kind, payload)
    payload = _encoded({**report, "artifact_type": f"{kind}-full"})
    result = summary(kind, payload)
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_bytes(payload)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(_encoded(result))
    return result


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=("compile-impact", "real-gold-retrieval"), required=True)
    parser.add_argument("--full", type=Path, required=True)
    parser.add_argument("--summary-out", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="Verify without rewriting either file")
    args = parser.parse_args(argv)
    if args.check:
        separate_paths(args.full, args.summary_out)
        expected = _encoded(summary(args.kind, args.full.read_bytes()))
        if args.summary_out.read_bytes() != expected:
            parser.error("Summary does not match the full report's bytes and aggregates")
    else:
        summarize_file(args.kind, args.full, args.summary_out)


if __name__ == "__main__":
    main()
