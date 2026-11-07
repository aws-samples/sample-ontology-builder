"""Compare two pinned graders once over the same complete saved receipts.

This tool runs no model or query. Production route evidence is supplied by the
candidate runner; missing/invalid evidence never excuses missing result metadata.
All case reports are private outputs. Stdout contains aggregate counts only.
"""

import argparse
import hashlib
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path
from types import ModuleType
from typing import Any

import check_answer_roles as roles


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def pinned(entry: dict[str, Any]) -> Path:
    path = Path(entry["path"])
    if sha256(path) != entry["sha256"]:
        raise ValueError("pinned_input_changed")
    return path


def read_pinned(entry: dict[str, Any]) -> Any:
    return json.loads(pinned(entry).read_text())


def load_checker(entry: dict[str, Any]) -> ModuleType:
    path = pinned(entry)
    spec = importlib.util.spec_from_file_location("pinned_previous_role_checker", path)
    if spec is None or spec.loader is None:
        raise ValueError("baseline_checker_unloadable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def route_status(
    answer: dict[str, Any], evidence: dict[str, Any] | None, allowed: set[str], code: str
) -> tuple[str, str]:
    """Measure route coverage separately; never rewrite the raw grader verdict."""
    engine = answer.get("engine")
    if engine == "direct":
        return "route_not_measured", "direct_final_route"
    if engine == "queryspec":
        return "measured", ""
    if engine != "ontop":
        return "invalid", "unknown_final_route"
    if not isinstance(evidence, dict):
        return "invalid", "route_evidence_missing"
    if (
        evidence.get("candidate_sha256") != code
        or evidence.get("source_sha256")
        != hashlib.sha256(str(answer.get("source", "")).encode()).hexdigest()
        or evidence.get("sql_sha256")
        != hashlib.sha256(str(answer.get("sql", "")).encode()).hexdigest()
        or evidence.get("knowledge_version") != answer.get("knowledge_version")
    ):
        return "invalid", "route_evidence_mismatch"
    if evidence.get("status") == "supported":
        return "measured", ""
    if evidence.get("status") == "unsupported" and evidence.get("reason") in allowed:
        return "route_not_measured", evidence["reason"]
    return "invalid", "route_analysis_invalid"


def coverage(answer: dict[str, Any]) -> dict[str, Any]:
    columns = answer.get("columns")
    count = len(columns) if isinstance(columns, list) else 0
    try:
        _, schema = roles.column_roles(answer)
    except roles.ReferenceUnavailable as error:
        return {"columns": count, "unknown": 0, "schema_issue": str(error)}
    return {
        "columns": count,
        "unknown": sum(item["role"] == "unknown" for item in schema),
        "schema_issue": "",
    }


def compare(execution_path: Path, batch_path: Path) -> dict[str, Any]:
    execution = json.loads(execution_path.read_text())
    plan = read_pinned(execution["plan"])
    batch = json.loads(batch_path.read_text())
    if (
        execution.get("schema_version") != 1
        or batch.get("schema_version") != 1
        or batch.get("execution_sha256") != sha256(execution_path)
        or batch.get("complete") is not True
    ):
        raise ValueError("complete_pinned_batch_required")
    if sha256(Path(roles.__file__)) != execution["checkers"]["new"]["sha256"]:
        raise ValueError("running_checker_differs_from_manifest")
    pinned(execution["checkers"]["new"])
    previous = load_checker(execution["checkers"]["old"])
    allowed = set(plan["route_policy"]["allowed_unsupported_reasons"])
    wanted = {(case["suite"], case["index"]): case for case in plan["cases"]}
    if len(wanted) != plan["total_questions"]:
        raise ValueError("plan_cases_invalid")
    sources = {suite["name"]: suite for suite in batch["suites"]}
    if len(sources) != len(batch["suites"]) or set(sources) != {
        suite["name"] for suite in execution["suites"]
    }:
        raise ValueError("batch_suites_invalid")
    results = []
    for suite in execution["suites"]:
        saved = sources[suite["name"]]
        records = roles.read_receipts(pinned(saved["receipts"]))
        evidence = read_pinned(saved["route_evidence"])
        before, after = read_pinned(suite["baseline_expected"]), read_pinned(suite["expected"])
        questions = [
            line.strip()
            for line in pinned(suite["questions"]).read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        if not (len(records) == len(before) == len(after) == len(questions) == suite["count"]):
            raise ValueError("suite_count_mismatch")
        if [record["question"] for record in records] != questions:
            raise ValueError("receipt_questions_differ_from_plan")
        base = Path(suite["reference_base"])
        for index, (old, new, record) in enumerate(zip(before, after, records, strict=True)):
            case = wanted.pop((suite["name"], index))
            if hashlib.sha256(record["question"].encode()).hexdigest() != case["question_sha256"]:
                raise ValueError("question_hash_mismatch")
            # Each grader is called exactly once for each case over these same records.
            old_result = previous.check(records, old, base)
            new_result = roles.check(records, new, base)
            answer = record.get("answer") or {}
            tabular = record["status"] == "answered" and bool(answer.get("columns"))
            if tabular:
                measured, why = route_status(
                    answer, evidence.get(case["id"]), allowed, execution["candidate_sha256"]
                )
                counts = coverage(answer)
            else:
                measured, why = "not_applicable", ""
                counts = {"columns": 0, "unknown": 0, "schema_issue": ""}
            results.append(
                {
                    "case_id": case["id"],
                    "question_sha256": case["question_sha256"],
                    "supported": case["supported"],
                    "engine": answer.get("engine", ""),
                    "tabular": tabular,
                    "old": old_result.outcome,
                    "new": new_result.outcome,
                    "old_reason": old_result.reason,
                    "new_reason": new_result.reason,
                    "measurement_status": measured,
                    "measurement_reason": why,
                    "coverage": counts,
                    "difference_review_required": old_result.outcome != new_result.outcome,
                }
            )
    if wanted or len(results) != plan["total_questions"]:
        raise ValueError("batch_incomplete")
    names = ("PASS", "FAIL", "UNVERIFIED")
    old_counts, new_counts = (Counter(row[field] for row in results) for field in ("old", "new"))
    transitions = Counter((row["old"], row["new"]) for row in results)
    measurements = Counter(row["measurement_status"] for row in results)
    producer = {}
    for engine in sorted({row["engine"] for row in results}):
        items = [row for row in results if row["engine"] == engine]
        measured_rows = [row for row in items if row["measurement_status"] == "measured"]
        producer[engine] = {
            "answers": len(items),
            "tabular_answers": sum(row["tabular"] for row in items),
            "measured_tabular_answers": len(measured_rows),
            "measured_columns": sum(row["coverage"]["columns"] for row in measured_rows),
            "measured_unknown_columns": sum(row["coverage"]["unknown"] for row in measured_rows),
            "measured_schema_issues": sum(
                bool(row["coverage"]["schema_issue"]) for row in measured_rows
            ),
            "route_not_measured": sum(
                row["measurement_status"] == "route_not_measured" for row in items
            ),
            "live_coverage": "measured" if measured_rows else "not_measured",
        }
    return {
        "schema_version": 1,
        "execution_sha256": sha256(execution_path),
        "batch_sha256": sha256(batch_path),
        "summary": {
            "questions": len(results),
            "old": {name: old_counts[name] for name in names},
            "new": {name: new_counts[name] for name in names},
            "transitions": {old: {new: transitions[old, new] for new in names} for old in names},
            "measurement_status": dict(measurements),
            "supported_unexpected_unverified": sum(
                row["supported"]
                and row["measurement_status"] != "route_not_measured"
                and row["new"] == "UNVERIFIED"
                for row in results
            ),
            "route_evidence_violations": measurements["invalid"],
            "unreviewed_differences": sum(row["difference_review_required"] for row in results),
            "new_unverified_reasons": dict(
                Counter(row["new_reason"] for row in results if row["new"] == "UNVERIFIED")
            ),
            "producer": producer,
        },
        "approval": {
            "ready": False,
            "reason": (
                "Independent difference and numeric correctness review is required; "
                "no automatic promotion."
            ),
        },
        "cases": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execution", type=Path, required=True)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists():
        raise ValueError("comparison_already_exists")
    report = compare(args.execution, args.batch)
    with args.out.open("x") as handle:
        handle.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
