"""Run one pre-registered role-contract batch from this checkout.

Default is an offline pin check. --execute is required for model/SELECT calls.
Question/change/trace writes stay local. Existing deployed readers, model settings,
definitions, verified examples, evidence and translator are retained.
"""

import argparse
import hashlib
import json
import os
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextvars import ContextVar
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

from compare_answer_role_graders import pinned, read_pinned, sha256

ROOT = Path(__file__).resolve().parents[1]
_question_deadline: ContextVar[float] = ContextVar("role_batch_deadline", default=float("inf"))
_project_open: ContextVar[Callable[[], bool]] = ContextVar(
    "role_batch_project_open", default=lambda: True
)


def source_digest(root: Path) -> str:
    found = (
        subprocess.run(
            [
                "git",
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
                "--",
                "packages",
                "scripts",
                "pyproject.toml",
                "uv.lock",
            ],
            cwd=root,
            capture_output=True,
            check=True,
        )
        .stdout.decode()
        .split("\0")
    )
    entries = [
        (name, sha256(root / name))
        for name in sorted(set(found))
        if name and (root / name).is_file()
    ]
    return hashlib.sha256(json.dumps(entries, separators=(",", ":")).encode()).hexdigest()


class ReadOnly:
    """Expose only explicitly approved read capabilities, not the original repository."""

    def __init__(self, source: Any, names: tuple[str, ...]) -> None:
        self._reads = {name: getattr(source, name) for name in names}

    def __getattr__(self, name: str) -> Any:
        if name not in self._reads:
            raise RuntimeError(f"remote_write_disabled:{name}")
        return self._reads[name]


class ArtifactOverlay:
    """Pinned inputs and local writes over a read-only operational artifact source."""

    def __init__(self, read: Callable[[str], str], seeds: dict[str, str]) -> None:
        self._read, self._seeds = read, dict(seeds)
        self.writes: dict[str, str] = {}
        self._deleted: set[str] = set()
        self._lock = threading.RLock()

    def get_json(self, key: str) -> str:
        with self._lock:
            if key in self._deleted:
                from application.artifacts import ArtifactNotFound

                raise ArtifactNotFound(key)
            if key in self.writes:
                return self.writes[key]
            if key in self._seeds:
                return self._seeds[key]
        return self._read(key)

    def put_json(self, key: str, body: str) -> None:
        with self._lock:
            self.writes[key] = body
            self._deleted.discard(key)

    def delete(self, key: str) -> None:
        with self._lock:
            self.writes.pop(key, None)
            self._deleted.add(key)

    def traces(self, question_id: str) -> list[dict[str, Any]]:
        with self._lock:
            values = [
                value
                for key, value in self.writes.items()
                if f"/questions/{question_id}/traces/" in key
            ]
        return [json.loads(value) for value in values]


class PinnedKnowledge:
    def __init__(self, version: Any) -> None:
        self.version = version

    def active(self, project: str) -> Any:
        if project != self.version.project_id:
            raise RuntimeError("project_outside_pinned_snapshot")
        return self.version

    def get(self, project: str, number: int) -> Any:
        version = self.active(project)
        if number != version.version:
            raise RuntimeError("version_outside_pinned_snapshot")
        return version

    def __getattr__(self, name: str) -> Any:
        raise RuntimeError(f"knowledge_write_disabled:{name}")


def isolate_runner(
    deployed: Any, version: Any, snapshot: str, actor: str, questions: Any, changes: Any
) -> tuple[Any, ArtifactOverlay]:
    """Capture pending terms once, then remove every writable deployed repository."""
    for pending in deployed.changes.pending_by(version.project_id, actor):
        changes.put(pending.model_copy(deep=True))
    overlay = ArtifactOverlay(deployed.artifacts.get_json, {version.snapshot_key: snapshot})
    runner = replace(
        deployed,
        questions=questions,
        changes=changes,
        artifacts=overlay,
        knowledge=PinnedKnowledge(version),
        sources=ReadOnly(deployed.sources, ("get", "list")),
        verified=ReadOnly(deployed.verified, ("get", "list")),
        version=version.version,
        start_part=None,
        operational=False,
    )
    return runner, overlay


class LocalBudgetStore:
    """Only the two capabilities EvaluationControl uses; no operational repository."""

    def __init__(self, stopped: threading.Event) -> None:
        self.stop_event = stopped

    def budget(self, run: Any) -> None:
        pass  # Counters live on this local run and are persisted after every question.

    def stopped(self, run: Any) -> bool:
        return self.stop_event.is_set() or bool(run.cancel_requested)


def make_control(
    settings: Any,
    manifest: dict[str, Any],
    deadline: float,
    stopped: threading.Event | None = None,
) -> Any:
    """One reservation pool across suites, with request-local time and project checks."""
    from application.knowledge.evaluation_control import EvaluationControl
    from application.knowledge.evaluation_models import EvaluationRun

    now = datetime.now(UTC)
    budget = EvaluationRun(
        id="local-role-budget",
        project_id="local-role-batch",
        requested_by="local-evaluation",
        created_at=now,
        base_version=1,
        model_id=settings.llm_model_id,
        candidate_model_id=settings.llm_model_id,
        cases=[],
        today=now.date(),
        status="running",
        max_scan_bytes=manifest["budget"]["scan_bytes"],
        max_model_micros=manifest["budget"]["model_micros"],
        runtime={"scan_limit_bytes": settings.question_scan_limit_bytes},
    )
    storage: Any = LocalBudgetStore(stopped if stopped is not None else threading.Event())
    return EvaluationControl(
        storage,
        budget,
        lambda: min(deadline, _question_deadline.get()) - time.monotonic(),
        lambda _project: _project_open.get()(),
    )


def budget_snapshot(control: Any) -> dict[str, Any]:
    with control._lock:
        return dict(control.run.model_dump(mode="json"))


def combined_stop(question: Any, budget: Any) -> Any:
    """Retain the question's lease/cancel check during the bounded Athena polling loop."""
    from application.analysis.analysis import Stop

    identity = question if question is not None else budget
    return Stop(
        identity.project_id,
        identity.question_id,
        lambda: budget.requested() or (question is not None and question.requested()),
    )


def bounded_factory(control: Any, original: Any) -> Any:
    def factory(
        source: Any, consume: Any, asked: int | None = None, /, *, stop: Any = None, **own: Any
    ) -> Any:
        question_stop = stop

        def with_question(
            s: Any, c: Any, cap: int | None = None, /, *, stop: Any = None, **own: Any
        ) -> Any:
            return original(s, c, cap, stop=combined_stop(question_stop, stop), **own)

        return control.factory(with_question)(source, consume, asked, stop=stop, **own)

    return factory


def bounded_scoped(control: Any, original: Any) -> Any:
    if original is None:
        return None

    def factory(
        source: Any, policy: str, asked: int | None = None, /, *, stop: Any = None, **own: Any
    ) -> Any:
        question_stop = stop

        def with_question(
            s: Any, p: str, cap: int | None = None, /, *, stop: Any = None, **own: Any
        ) -> Any:
            return original(s, p, cap, stop=combined_stop(question_stop, stop), **own)

        return control.scoped(with_question)(source, policy, asked, stop=stop, **own)

    return factory


def route_evidence(
    answer: dict[str, Any], traces: list[dict[str, Any]], candidate: str
) -> dict[str, Any]:
    """Follow a unique producer-attested preservation chain, never SQL similarity."""
    source = hashlib.sha256(str(answer.get("source", "")).encode()).hexdigest()
    sql = hashlib.sha256(str(answer.get("sql", "")).encode()).hexdigest()
    found = [
        span
        for trace in traces
        for span in trace.get("spans", [])
        if span.get("kind") in {"answer.columns", "answer.columns.recount"}
        and span.get("producer") == "ontop"
        and span.get("source_sha256") == source
        and span.get("knowledge_version") == answer.get("knowledge_version")
        and span.get("status") == "completed"
    ]
    decisions: dict[str, set[tuple[str, str]]] = {}
    edges: dict[str, set[str]] = {}
    blocked: set[str] = set()

    def digest(value: Any) -> bool:
        return (
            isinstance(value, str)
            and len(value) == 64
            and all(char in "0123456789abcdef" for char in value)
        )

    for item in found:
        if item["kind"] == "answer.columns":
            origin, status, reason = (
                item.get("sql_sha256"),
                item.get("analysis_status"),
                item.get("reason", ""),
            )
            if (
                digest(origin)
                and isinstance(status, str)
                and status in {"supported", "unsupported", "invalid"}
                and isinstance(reason, str)
            ):
                decisions.setdefault(origin, set()).add((status, reason))
            continue
        before, after = item.get("old_sql_sha256"), item.get("new_sql_sha256")
        if not digest(before):
            continue
        if (
            not digest(after)
            or item.get("columns_preserved") is not True
            or item.get("schema_preserved") is not True
            or item.get("reason") != "date_literals_shifted"
        ):
            blocked.add(before)
        else:
            edges.setdefault(before, set()).add(after)
    chains = []
    for origin, choices in decisions.items():
        node, seen, steps = origin, set(), 0
        while node not in seen and node not in blocked:
            seen.add(node)
            following = edges.get(node, set())
            if node == sql:
                if not following and len(choices) == 1:
                    status, reason = next(iter(choices))
                    chains.append((origin, status, reason, steps))
                break
            if len(following) != 1:
                break
            node = next(iter(following))
            steps += 1
    origin, status, reason, steps = (
        chains[0] if len(chains) == 1 else ("", "invalid", "route_evidence_missing_or_ambiguous", 0)
    )
    return {
        "candidate_sha256": candidate,
        "source_sha256": source,
        "sql_sha256": sql,
        "knowledge_version": answer.get("knowledge_version"),
        "status": status,
        "reason": reason,
        "original_sql_sha256": origin,
        "recount_steps": steps,
    }


def write_json(path: Path, value: Any) -> dict[str, str]:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)
    return {"path": str(path), "sha256": sha256(path)}


def validate_execution(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    manifest = json.loads(path.read_text())
    plan = read_pinned(manifest["plan"])
    if manifest.get("schema_version") != 1 or plan["total_questions"] != 58:
        raise ValueError("registered_58_question_plan_required")
    account = manifest.get("expected_account")
    if not isinstance(account, str) or len(account) != 12 or not account.isdigit():
        raise ValueError("captured_account_required")
    if source_digest(ROOT) != manifest["candidate_sha256"]:
        raise ValueError("candidate_source_changed")
    for entry in manifest["checkers"].values():
        pinned(entry)
    if manifest["checkers"]["old"]["sha256"] != plan["baseline_checker_sha256"]:
        raise ValueError("baseline_checker_changed")
    read_pinned(manifest["settings"])
    for entry in plan["input_pins"]:
        if sha256(Path(entry["backup"])) != entry["sha256"]:
            raise ValueError("baseline_input_changed")
        if (
            entry["kind"] == "independent_reference"
            and sha256(Path(entry["source"])) != entry["sha256"]
        ):
            raise ValueError("independent_reference_changed")
    baseline_expected = {
        Path(entry["backup"]).parent.name: entry["sha256"]
        for entry in plan["input_pins"]
        if entry["kind"] == "expected"
    }
    by_name = {item["name"]: item for item in plan["suites"]}
    planned = {(item["suite"], item["index"]): item["question_sha256"] for item in plan["cases"]}
    if len(planned) != 58 or len(plan["cases"]) != 58:
        raise ValueError("plan_cases_invalid")
    if len(manifest["suites"]) != len(by_name):
        raise ValueError("suite_count_changed")
    count = 0
    for suite in manifest["suites"]:
        original = by_name.pop(suite["name"])
        if suite["count"] != original["count"] or suite["project_id"] != original["project_id"]:
            raise ValueError("registered_suite_changed")
        for field in (
            "questions",
            "expected",
            "baseline_expected",
            "snapshot",
            "knowledge_version",
        ):
            pinned(suite[field])
        if suite["expected"]["sha256"] != original["fixture_sha256"]:
            raise ValueError("registered_expected_changed")
        if suite["baseline_expected"]["sha256"] != baseline_expected.get(suite["name"]):
            raise ValueError("baseline_expected_changed")
        if suite["reference_base"] != original["reference_base"]:
            raise ValueError("independent_reference_base_changed")
        if (
            Path(suite["questions"]["path"]).read_bytes()
            != Path(original["questions"]).read_bytes()
        ):
            raise ValueError("registered_questions_changed")
        questions = [
            line.strip()
            for line in pinned(suite["questions"]).read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        if len(questions) != suite["count"]:
            raise ValueError("registered_question_count_changed")
        before, after = read_pinned(suite["baseline_expected"]), read_pinned(suite["expected"])
        if len(before) != len(after) or len(after) != len(questions):
            raise ValueError("registered_expected_count_changed")
        if any(
            old["q"] != new["q"] or new["q"] not in question
            for old, new, question in zip(before, after, questions, strict=True)
        ):
            raise ValueError("registered_expected_question_changed")
        for index, question in enumerate(questions):
            if hashlib.sha256(question.encode()).hexdigest() != planned.pop(
                (suite["name"], index), None
            ):
                raise ValueError("registered_question_order_or_hash_changed")
        version, snapshot = read_pinned(suite["knowledge_version"]), read_pinned(suite["snapshot"])
        if (
            version["project_id"] != suite["project_id"]
            or snapshot["project_id"] != suite["project_id"]
            or version["version"] != snapshot["version"]
        ):
            raise ValueError("snapshot_version_mismatch")
        count += suite["count"]
    budget = manifest["budget"]
    if (
        any(
            type(budget.get(field)) is not int
            for field in ("model_micros", "scan_bytes", "question_seconds", "wall_seconds")
        )
        or type(manifest.get("max_parallel_suites")) is not int
    ):
        raise ValueError("integer_execution_limits_required")
    if (
        by_name
        or planned
        or count != 58
        or type(budget["model_micros"]) is not int
        or not 0 < budget["model_micros"] <= 12_000_000
        or type(budget["scan_bytes"]) is not int
        or not 0 < budget["scan_bytes"] <= 20 * 1024**3
        or not 0 < budget["question_seconds"] <= 900
        or not 0 < budget["wall_seconds"] <= 1800
        or not 1 <= manifest["max_parallel_suites"] <= 2
    ):
        raise ValueError("batch_budget_or_count_invalid")
    return manifest, plan


def check_account(expected: str) -> None:
    """Verify the already configured profile; never log in, assume a new operator, or print IDs."""
    if not os.environ.get("AWS_PROFILE"):
        raise ValueError("configured_aws_profile_required")
    import boto3

    from adapters.models.bedrock import drop_foreign_key

    drop_foreign_key()
    if boto3.client("sts").get_caller_identity()["Account"] != expected:
        raise ValueError("execution_account_mismatch")


def run_suite(
    suite: dict[str, Any], settings: Any, manifest: dict[str, Any], directory: Path, control: Any
) -> dict[str, Any]:
    # Imported only after the offline manifest checks and explicit --execute.
    from adapters.execution.deployed_runner import deployed_runner
    from adapters.persistence.repository import DynamoProjectRepository
    from adapters.warehouse.analysis import capped_query, scoped_query
    from application.knowledge.change_store import InMemoryChangeRepository
    from application.knowledge.evaluation_control import BudgetExhausted
    from application.knowledge.knowledge_store import KnowledgeVersion
    from application.questions.question_store import InMemoryQuestionRepository, Question
    from core.model_budget import using_budget

    directory.mkdir()
    version = KnowledgeVersion.model_validate(read_pinned(suite["knowledge_version"]))
    projects = ReadOnly(DynamoProjectRepository(settings.table_name), ("get",))
    deployed = deployed_runner(
        settings,
        query_factory=capped_query(settings.question_scan_limit_bytes),
        scoped_query=scoped_query(settings.question_scan_limit_bytes)
        if settings.scope_engine
        else None,
        start_part=None,
        project_open=lambda project: projects.get(project) is not None,
    )
    runner, overlay = isolate_runner(
        deployed,
        version,
        pinned(suite["snapshot"]).read_text(),
        suite["asked_by"],
        InMemoryQuestionRepository(membership_writes=deployed.membership_writes),
        InMemoryChangeRepository(),
    )
    runner = replace(
        runner,
        query_factory=bounded_factory(control, runner.query_factory),
        scoped_query=bounded_scoped(control, runner.scoped_query),
        model_client=control.client(runner.model_client),
    )
    questions = [
        line.strip()
        for line in pinned(suite["questions"]).read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    records: list[dict[str, Any]] = []
    routes: dict[str, Any] = {}
    failure = ""
    for index, text in enumerate(questions):
        until = _question_deadline.set(time.monotonic() + manifest["budget"]["question_seconds"])
        project = _project_open.set(lambda: runner.project_open(suite["project_id"]))
        try:
            if control.exhausted:
                raise BudgetExhausted()
            control.check()
            question = Question(
                id=f"local-role-{suite['name']}-{index:02d}",
                project_id=suite["project_id"],
                conversation_id=f"local-role-conversation-{suite['name']}-{index:02d}",
                question=text,
                asked_by=suite["asked_by"],
                asked_at=datetime.now(UTC),
                status="running",
            )
            runner.questions.put(question)
            with using_budget(control):
                runner.run({"project_id": question.project_id, "question_id": question.id})
            stored = runner.questions.get(question.project_id, question.id)
            if stored is None or stored.status == "running":
                raise RuntimeError("question_did_not_finish")
            record = stored.model_dump(mode="json")
            records.append(record)
            traces = overlay.traces(question.id)
            write_json(directory / f"trace-{index:02d}.json", traces)
            if (record.get("answer") or {}).get("engine") == "ontop":
                routes[f"{suite['name']}-{index:02d}"] = route_evidence(
                    record["answer"], traces, manifest["candidate_sha256"]
                )
            write_json(directory / "receipts.json", records)
            write_json(directory / "routes.json", routes)
            write_json(directory / "budget-observed.json", budget_snapshot(control))
        except BaseException as error:
            failure = type(error).__name__
            break  # No retry, replay, or second model attempt by this harness.
        finally:
            _question_deadline.reset(until)
            _project_open.reset(project)
    receipt_pin = write_json(directory / "receipts.json", records)
    route_pin = write_json(directory / "routes.json", routes)
    return {
        "name": suite["name"],
        "expected": suite["count"],
        "completed": len(records),
        "complete": len(records) == suite["count"] and not failure,
        "failure": failure,
        "receipts": receipt_pin,
        "route_evidence": route_pin,
    }


def execute_suites(
    settings: Any,
    manifest: dict[str, Any],
    directory: Path,
    control: Any,
    stopped: threading.Event,
) -> tuple[list[dict[str, Any]], bool]:
    """Publish cancellation before executor shutdown waits for in-flight provider calls."""
    results: list[dict[str, Any]] = []
    interrupted = False
    futures: dict[Any, str] = {}
    pool = ThreadPoolExecutor(max_workers=manifest["max_parallel_suites"])
    try:
        futures = {
            pool.submit(
                run_suite, suite, settings, manifest, directory / suite["name"], control
            ): suite["name"]
            for suite in manifest["suites"]
        }
        for future in as_completed(futures):
            try:
                results.append(future.result())
            except Exception as error:
                results.append(
                    {
                        "name": futures[future],
                        "complete": False,
                        "completed": 0,
                        "failure": type(error).__name__,
                    }
                )
            write_json(directory / "progress.json", results)
            write_json(directory / "budget.json", budget_snapshot(control))
    except BaseException:
        interrupted = True
        stopped.set()
        with control._lock:
            control.run.cancel_requested = True
        # _paused is checked before the control's cached project/stopped read.
        control.pause()
        for future in futures:
            future.cancel()
    finally:
        pool.shutdown(wait=True, cancel_futures=interrupted)
    completed = {result["name"] for result in results}
    for future, name in futures.items():
        if name in completed:
            continue
        try:
            results.append(future.result())
        except BaseException as error:
            results.append(
                {"name": name, "complete": False, "completed": 0, "failure": type(error).__name__}
            )
    return results, interrupted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    manifest, _ = validate_execution(args.manifest)
    if not args.execute:
        print(json.dumps({"ready": True, "questions": 58, "executed": False}))
        return 0
    if args.out.exists():
        raise ValueError("batch_output_already_exists")
    args.out.mkdir(parents=True)
    # Set the pinned settings before importing deployed adapters that capture this reader.
    from application.settings import Settings

    settings = Settings.model_validate(read_pinned(manifest["settings"]))
    check_account(manifest["expected_account"])
    deadline = time.monotonic() + manifest["budget"]["wall_seconds"]
    stopped = threading.Event()
    control = make_control(settings, manifest, deadline, stopped)
    with patch("application.settings.get_settings", return_value=settings):
        results, interrupted = execute_suites(settings, manifest, args.out, control, stopped)
    result = {
        "schema_version": 1,
        "execution_sha256": sha256(args.manifest),
        "complete": not interrupted
        and all(suite["complete"] for suite in results)
        and sum(suite["completed"] for suite in results) == 58
        and source_digest(ROOT) == manifest["candidate_sha256"],
        "suites": sorted(results, key=lambda item: item["name"]),
        "budget": write_json(args.out / "budget.json", budget_snapshot(control)),
        "interrupted": interrupted,
    }
    write_json(args.out / "batch.json", result)
    print(
        json.dumps(
            {
                "complete": result["complete"],
                "completed": sum(suite["completed"] for suite in results),
            }
        )
    )
    return 0 if result["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
