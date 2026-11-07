"""Replay pinned Ontop captures through the production path, cap and receipt.

The model, translator and SQL result ports are fixed local fixtures. In particular,
the SQL port replaces the source/firewall boundary: this checks metadata transport,
not the original warehouse values, permissions or complete customer execution.
The context fixture must say whether its snapshot and rows are synthetic.
"""

import argparse
import hashlib
import json
import socket
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import patch

from compare_answer_role_graders import coverage, pinned, read_pinned, route_status, sha256
from run_answer_role_batch import route_evidence

from application.analysis.analysis import Stop
from application.questions.question_runner import QuestionRunner
from application.questions.scoped_sql import Billed, later_sql
from core.analysis.athena import QueryResult
from core.knowledge.model import KnowledgeSnapshot
from core.query.column_schema import ColumnRole, ColumnSchema
from core.query.execution_trace import Trace, tracing
from core.query.firewall import EVERYTHING, DataScope
from core.query.path import PathAnswer


def text_hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def runtime_sources() -> list[Path]:
    """Reject a different checkout's editable install even when input pins match."""
    root = Path(__file__).resolve().parents[1]
    sources = {Path(__file__).resolve()}
    for name, module in tuple(sys.modules.items()):
        if name.split(".")[0] not in {"core", "application"}:
            continue
        location = getattr(module, "__file__", None)
        if location is None:
            continue
        path = Path(location).resolve()
        expected = root / "packages" / name.replace(".", "/")
        if path not in {expected.with_suffix(".py"), expected / "__init__.py"}:
            raise ValueError("runtime_from_different_checkout")
        sources.add(path)
    sources |= {
        root / "scripts" / f"{name}.py"
        for name in ("check_answer_roles", "compare_answer_role_graders", "run_answer_role_batch")
    }
    return sorted(sources)


def forbidden(*_args: Any, **_kwargs: Any) -> Any:
    raise RuntimeError("unconfigured_offline_port")


class Unavailable:
    def __getattr__(self, _name: str) -> Any:
        raise RuntimeError("unconfigured_offline_repository")


@contextmanager
def no_network() -> Iterator[list[str]]:
    """Fail closed even if an unexpected path tries to open a network connection."""
    attempts: list[str] = []

    def blocked(*_args: Any, **_kwargs: Any) -> Any:
        attempts.append("blocked")
        raise RuntimeError("offline_network_forbidden")

    with (
        patch.object(socket, "create_connection", blocked),
        patch.object(socket.socket, "connect", blocked),
        patch.object(socket.socket, "connect_ex", blocked),
        patch.object(socket, "getaddrinfo", blocked),
    ):
        yield attempts


class FixedModel:
    def __init__(self, source: str) -> None:
        self.source, self.calls = source, 0

    def converse(self, **_kwargs: Any) -> dict[str, Any]:
        self.calls += 1
        if self.calls != 1:
            raise RuntimeError("unexpected_model_retry")
        return {
            "output": {
                "message": {
                    "content": [{"toolUse": {"input": {"answerable": True, "sparql": self.source}}}]
                }
            },
            "usage": {"inputTokens": 0, "outputTokens": 0},
        }


class CapturedRunner(QuestionRunner):
    """Keep later_runner and later.shown intact; replace only sql_runner."""

    result_stub: QueryResult
    received_sql: list[str]

    def sql_runner(
        self,
        project_id: str,
        snapshot: KnowledgeSnapshot,
        scope: DataScope = EVERYTHING,
        billed: Billed | None = None,
        stop: Stop | None = None,
    ) -> Callable[..., QueryResult]:
        def result(_table: str, sql: str, *_args: Any, **_kwargs: Any) -> QueryResult:
            self.received_sql.append(sql)
            if len(self.received_sql) != 1:
                raise RuntimeError("unexpected_sql_retry")
            return self.result_stub

        return result


def run_capture(
    captured: dict[str, Any],
    context: dict[str, Any],
    expected: dict[str, Any],
    candidate: str,
) -> dict[str, Any]:
    """Expected roles come from the pinned capture, never from the running producer."""
    source, head, native = (captured[key] for key in ("sparql", "head", "native_sql"))
    if not all(isinstance(item, str) and item for item in (source, head, native)):
        raise ValueError("capture_strings_required")
    if context.get("snapshot_provenance") not in {"synthetic", "matching_capture"}:
        raise ValueError("snapshot_provenance_required")
    if context.get("rows_provenance") != "synthetic":
        raise ValueError("synthetic_result_stub_required")
    schema = ColumnSchema(
        columns=tuple(ColumnRole(role=role) for role in captured["expected_roles"])
    )
    snapshot = KnowledgeSnapshot.model_validate(context["snapshot"])
    stub = context["result_stub"]
    if stub["columns"] != expected["columns"] or len(stub["columns"]) != len(schema.columns):
        raise ValueError("independent_column_expectation_mismatch")
    if len(stub["types"]) != len(stub["columns"]) or any(
        len(row) != len(stub["columns"]) for row in stub["rows"]
    ):
        raise ValueError("invalid_result_stub")
    if not expected.get("basis") or not expected.get("sql_sha256"):
        raise ValueError("independent_expectation_required")
    model = FixedModel(source)
    translations: list[tuple[str, int, str]] = []

    def translate(project_id: str, version: int, sparql: str) -> dict[str, str]:
        translations.append((project_id, version, sparql))
        if translations != [(snapshot.project_id, snapshot.version, source)]:
            raise RuntimeError("capture_translation_input_changed")
        return {"sql": native, "head": head}

    unavailable: Any = Unavailable()
    runner = CapturedRunner(
        questions=unavailable,
        knowledge=unavailable,
        artifacts=unavailable,
        sources=unavailable,
        model_id="offline-capture",
        model_client=lambda: model,
        query_factory=forbidden,
        translate=translate,
        direct=False,
        review=False,
        ontop_skip_after_error=False,
        operational=False,
    )
    runner.result_stub = QueryResult(
        columns=list(stub["columns"]),
        rows=[list(row) for row in stub["rows"]],
        types=tuple(stub["types"]),
        scanned_bytes=0,
    )
    runner.received_sql = []
    trace = Trace(identity={})
    with no_network() as attempts, tracing(trace):
        [path] = runner.later(
            snapshot.project_id, EVERYTHING, today=date.fromisoformat(context["today"])
        )
        answer = path.run("Offline captured projection contract.", snapshot, ())
    # This is a PathAnswer round trip, not a claim to run QuestionRunner.run/storage.
    restored = PathAnswer.model_validate_json(answer.model_dump_json())
    public = {
        **restored.model_dump(mode="json"),
        "engine": path.engine,
        "knowledge_version": snapshot.version,
    }
    evidence = route_evidence(public, [{"spans": trace.spans}], candidate)
    measured = route_status(public, evidence, set(), candidate)
    covered = coverage(public)
    checks = {
        "answered": answer.status == "answered",
        "source_unchanged": answer.source == source,
        "one_fixed_model_response": model.calls == 1,
        "one_fixed_translation": len(translations) == 1,
        "one_sql_stub_response": len(runner.received_sql) == 1,
        "expected_columns": answer.columns == expected["columns"],
        "expected_roles": answer.column_schema == schema,
        "roundtrip_preserves_schema": restored.column_schema == schema,
        "synthetic_rows_unchanged": answer.rows == stub["rows"],
        "shown_sql_is_executed_sql": runner.received_sql == [answer.sql],
        "cap_is_idempotent": bool(answer.sql) and later_sql(answer.sql) == answer.sql,
        "sql_matches_frozen_baseline": text_hash(answer.sql) == expected["sql_sha256"],
        "receipt_is_measured": measured == ("measured", ""),
        "receipt_matches_final_sql": evidence["sql_sha256"] == text_hash(answer.sql)
        and evidence["original_sql_sha256"] == text_hash(answer.sql),
        "no_missing_or_unknown_roles": not covered["schema_issue"] and covered["unknown"] == 0,
        "no_network_attempts": not attempts,
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "input_hashes": {
            "sparql": text_hash(source),
            "head": text_hash(head),
            "native_sql": text_hash(native),
        },
        "snapshot_provenance": context["snapshot_provenance"],
        "rows_provenance": context["rows_provenance"],
        "fixed_model_responses": model.calls,
        "fixed_translator_responses": len(translations),
        "sql_stub_responses": len(runner.received_sql),
        "network_attempts": len(attempts),
        "model_calls": 0,
        "aws_calls": 0,
        "sql_executions": 0,
        "answer": public,
        "trace": {"spans": trace.spans},
        "route_evidence": evidence,
        "coverage": covered,
        "measurement_status": measured[0],
    }


def run_manifest(manifest_path: Path, out: Path) -> dict[str, Any]:
    manifest = json.loads(manifest_path.read_text())
    if manifest.get("schema_version") != 1 or not manifest.get("cases"):
        raise ValueError("invalid_capture_manifest")
    # Validate every input before running any case or creating outputs.
    for entry in [*manifest["code_pins"], *manifest.get("evidence_pins", [])]:
        pinned(entry)
    loaded = [
        (
            read_pinned(case["capture"]),
            read_pinned(case["context"]),
            read_pinned(case["expected"]),
        )
        for case in manifest["cases"]
    ]
    pinned_paths = {Path(entry["path"]).resolve() for entry in manifest["code_pins"]}
    if not set(runtime_sources()).issubset(pinned_paths):
        raise ValueError("runtime_source_not_pinned")
    code = text_hash(json.dumps(manifest["code_pins"], sort_keys=True, separators=(",", ":")))
    out.mkdir(parents=True, exist_ok=False)
    reports = []
    for index, (captured, context, expected) in enumerate(loaded, 1):
        try:
            report = run_capture(captured, context, expected, code)
        except Exception as error:
            # Customer input and provider exception text never go to stdout.
            report = {"passed": False, "exception_type": type(error).__name__}
        (out / f"case-{index:03d}.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        )
        reports.append(report)
    summary = {
        "schema_version": 1,
        "manifest_sha256": sha256(manifest_path),
        "code_pins_sha256": code,
        "cases": len(reports),
        "passed": sum(report["passed"] for report in reports),
        "failed": sum(not report["passed"] for report in reports),
        "model_calls": 0,
        "aws_calls": 0,
        "sql_executions": 0,
        "scope": "production Ontop generation, later cap, PathAnswer JSON and private receipt",
        "not_measured": [
            "original customer snapshot, values, permissions or complete execution",
            "QuestionRunner.run, durable storage, API and browser",
            "live model, translator and warehouse",
        ],
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        result = run_manifest(args.manifest, args.out)
    except Exception as error:
        print(json.dumps({"passed": 0, "error_type": type(error).__name__}))
        return 1
    print(json.dumps(result))
    return int(result["failed"] != 0)


if __name__ == "__main__":
    raise SystemExit(main())
