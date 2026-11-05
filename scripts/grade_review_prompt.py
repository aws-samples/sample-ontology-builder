"""Grade the synthetic ratio/role prompt A/B by executing its specs locally.

The two sides use their own core. No model or warehouse request is made here.
The source report comes from prompt_ab.py; this adds outcome checks that a count
of compilable specs cannot provide.
"""

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "scripts/tests/fixtures/review_prompt_ab"


def token_totals(answers: list[dict[str, Any]]) -> dict[str, int]:
    totals: Counter[str] = Counter()
    for answer in answers:
        usage = answer.get("model_response", {}).get("usage")
        if not isinstance(usage, dict):
            totals["unknown_usage_calls"] += 1
            continue
        for key in ("inputTokens", "cacheReadInputTokens", "cacheWriteInputTokens", "outputTokens"):
            totals[key] += int(usage.get(key, 0))
    totals["all_input_tokens"] = sum(
        totals[key] for key in ("inputTokens", "cacheReadInputTokens", "cacheWriteInputTokens")
    )
    return dict(totals)


def matches(case: dict[str, Any], status: str, rows: list[list[Any]]) -> bool:
    if case["kind"] == "clarification":
        return status == "needs_clarification"
    if status != "answered":
        return False
    expected = case["expected"]
    try:
        if case["kind"] == "ratio":
            return (
                len(rows) == 1
                and len(rows[0]) == 1
                and math.isclose(float(rows[0][0]), float(expected), rel_tol=1e-6, abs_tol=1e-8)
            )
        if case["kind"] in {"origin", "destination"}:
            return (
                len(rows) == len(expected)
                and all(len(row) == 2 for row in rows)
                and {str(row[0]): int(row[1]) for row in rows} == expected
            )
        if case["kind"] == "both":
            return sorted((str(row[0]), str(row[1]), int(row[2])) for row in rows) == sorted(
                tuple(row) for row in expected
            )
    except TypeError, ValueError, IndexError:
        return False
    return False


def worker(args: argparse.Namespace) -> None:
    sys.path.insert(0, str(args.core))
    import duckdb
    import sqlglot

    from core.analysis.athena import QueryResult
    from core.knowledge.model import KnowledgeSnapshot
    from core.query.answer import answer
    from core.query.engines import ReplayEngine
    from core.query.spec import QuerySpec

    snapshot = KnowledgeSnapshot.model_validate_json((args.fixture / "snapshot.json").read_text())
    rows = json.loads((args.fixture / "rows.json").read_text())
    cases = {
        item["id"]: item
        for line in args.cases.read_text().splitlines()
        if (item := json.loads(line))
    }
    report = json.loads(args.report.read_text())
    db = duckdb.connect()

    def identifier(value: str) -> str:
        return '"' + value.replace('"', '""') + '"'

    for table in snapshot.tables:
        db.execute(f"CREATE SCHEMA IF NOT EXISTS {identifier(table.database)}")
        columns = ", ".join(
            f"{identifier(column.name)} "
            + {"string": "VARCHAR", "bigint": "BIGINT"}.get(column.type, column.type)
            for column in table.columns
        )
        name = f"{identifier(table.database)}.{identifier(table.name)}"
        db.execute(f"CREATE TABLE {name} ({columns})")
        for row in rows[table.id]:
            db.execute(f"INSERT INTO {name} VALUES ({','.join('?' for _ in row)})", row)

    def run_sql(_table: str, sql: str, *_checked: str) -> QueryResult:
        translated = sqlglot.transpile(sql, read="trino", write="duckdb")[0]
        cursor = db.execute(translated)
        return QueryResult(
            columns=[column[0] for column in cursor.description],
            rows=[
                [None if value is None else str(value) for value in row]
                for row in cursor.fetchall()
            ],
            scanned_bytes=0,
        )

    class NoModel:
        def converse(self, **_request: Any) -> Any:
            raise RuntimeError("semantic grading must not call a model")

    results = []
    for item in report["answers"][args.side]:
        if item.get("path") != "intent":
            continue
        case = cases[item["case"]]
        record: dict[str, Any] = {"case": case["id"], "run": item["run"], "kind": case["kind"]}
        authored = item.get("detail", {}).get("spec")
        if authored is None or item.get("unasked"):
            results.append(record | {"status": "invalid", "match": False})
            continue
        try:
            result = answer(
                case["question"],
                snapshot,
                client=NoModel(),
                model_id=report["model"],
                engine=ReplayEngine(QuerySpec.model_validate(authored)),
                run_sql=run_sql,
                today=date.fromisoformat(case["as_of"]),
                check=False,
                later=[],
            )
            record |= {
                "status": result.status,
                "match": matches(case, result.status, result.rows),
                "rows": result.rows,
                "notes": [note.code for note in result.notes],
                "refusal": result.refusal.code if result.refusal else None,
            }
        except Exception as error:
            record |= {"status": "error", "match": False, "error_type": type(error).__name__}
        results.append(record)
    db.close()
    args.out.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    parser.add_argument("--cases", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--side", choices=["base", "candidate"])
    parser.add_argument("--core", type=Path)
    args = parser.parse_args()
    if args.cases is None:
        args.cases = args.fixture / "cases.jsonl"
    if args.side:
        worker(args)
        return 0
    from compile_impact import freeze

    source = json.loads(args.report.read_text())
    fixture_hashes = {
        name: hashlib.sha256((args.fixture / name).read_bytes()).hexdigest()
        for name in ("snapshot.json", "rows.json")
    }
    fixture_hashes["cases.jsonl"] = hashlib.sha256(args.cases.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(prefix="review-prompt-grade-") as temporary:
        folder = Path(temporary)
        versions = freeze(ROOT, source["base"], folder)
        cores = {
            "base": folder / "base/packages",
            "candidate": folder / "current/packages",
        }
        results = {}
        for side, core in cores.items():
            path = folder / f"{side}.json"
            subprocess.run(
                [
                    sys.executable,
                    __file__,
                    "--report",
                    str(args.report.resolve()),
                    "--fixture",
                    str(args.fixture.resolve()),
                    "--cases",
                    str(args.cases.resolve()),
                    "--out",
                    str(path),
                    "--side",
                    side,
                    "--core",
                    str(core),
                ],
                check=True,
                env=os.environ | {"PYTHONPATH": str(core)},
                capture_output=True,
                text=True,
            )
            results[side] = json.loads(path.read_text())
    summary: dict[str, Any] = {
        "scope": (
            "Synthetic intent specs, replayed with each side's core; review and fallback disabled"
        ),
        "base": source["base"],
        "measured_dirty_tree": source.get("dirty", False),
        "candidate_request_digests": source.get("digests", {}),
        "source_report_sha256": hashlib.sha256(args.report.read_bytes()).hexdigest(),
        "graded_sources": versions,
        "fixture_sha256": fixture_hashes,
        "model": source["model"],
        "calls": source.get("calls"),
        "spent": source.get("spent"),
        "prompt_ab_verdict": source.get("verdict"),
        "sides": {},
        "limitations": [
            "Small synthetic sample; not customer execution accuracy.",
            "Compares each prompt together with its own execution core, "
            "not the isolated effect of the prompt.",
            "Clarification cases check the needs_clarification status, not option wording.",
            "The prompt_ab verdict counts shape failures, "
            "not the numeric expectations graded here.",
        ],
    }
    for side, items in results.items():
        by_case: dict[str, Counter[str]] = {}
        for item in items:
            counts = by_case.setdefault(item["case"], Counter())
            counts["runs"] += 1
            counts["matched"] += int(item["match"])
        summary["sides"][side] = {
            "runs": len(items),
            "matched": sum(item["match"] for item in items),
            "observed_tokens": token_totals(source["answers"][side]),
            "by_case": by_case,
            "results": items,
        }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    for side, result in summary["sides"].items():
        print(f"{side}: {result['matched']}/{result['runs']} synthetic expectations matched")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
