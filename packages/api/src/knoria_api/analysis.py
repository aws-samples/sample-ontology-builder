"""The initial-analysis pipeline, one function per stage.

Step Functions calls these through the worker Lambda (`workers.handler`); local runs
and tests call them in order through `InlineStarter`. Either way the stages and the
records they write are the same.
"""

import contextlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import boto3

from knoria_api.analysis_store import (
    AnalysisRepository,
    AnalysisRun,
    TableResult,
    save_profile,
)
from knoria_api.artifacts import ArtifactStore
from knoria_api.settings import get_settings
from knoria_api.source_access import session_for, target_for
from knoria_api.source_store import Source, SourceRepository, load_catalog
from knoria_core.analysis.profile import ScanBudget, TableProfile, profile_table
from knoria_core.sources.catalog import Table

ProfileFn = Callable[[Source, Table, ScanBudget], TableProfile]


def profile_source_table(source: Source, table: Table, budget: ScanBudget) -> TableProfile:
    return profile_table(session_for(source), target_for(source, get_settings()), table, budget)


@dataclass
class Pipeline:
    runs: AnalysisRepository
    sources: SourceRepository
    artifacts: ArtifactStore
    profile_fn: ProfileFn = profile_source_table

    def _run(self, event: dict[str, Any]) -> AnalysisRun:
        run = self.runs.get(event["project_id"], event["run_id"])
        if run is None:
            raise LookupError(f"analysis run {event['run_id']} not found")
        return run

    def prepare(self, event: dict[str, Any]) -> dict[str, Any]:
        run = self._run(event)
        catalog = load_catalog(self.artifacts, run.catalog_key)
        self.runs.put(run.model_copy(update={"stage": "profile"}))
        return {
            "tables": [
                {**_ids(run), "database": t.database, "table": t.name} for t in catalog.tables
            ]
        }

    def profile(self, event: dict[str, Any]) -> dict[str, Any]:
        run = self._run(event)
        source = self.sources.get(run.project_id, run.source_id)
        catalog = load_catalog(self.artifacts, run.catalog_key)
        table = next(
            t for t in catalog.tables if (t.database, t.name) == (event["database"], event["table"])
        )
        budget = ScanBudget(
            remaining=lambda: run.budget_bytes - self._scanned(run),
            consume=lambda n: self.runs.add_scanned(run.project_id, run.id, n),
        )
        profile = self.profile_fn(source, table, budget)
        save_profile(self.artifacts, run, profile)
        return TableResult(
            database=profile.database,
            table=profile.table,
            status=profile.status,
            scanned_bytes=profile.scanned_bytes,
            error=profile.error,
        ).model_dump()

    def _scanned(self, run: AnalysisRun) -> int:
        current = self.runs.get(run.project_id, run.id)
        return current.scanned_bytes if current else 0

    def finalize(self, event: dict[str, Any]) -> dict[str, Any]:
        run = self._run(event)
        tables = [TableResult.model_validate(r) for r in event["results"]]
        done = run.model_copy(
            update={
                "status": "succeeded",
                "stage": "done",
                "tables": tables,
                "finished_at": datetime.now(UTC),
            }
        )
        self.runs.put(done)
        return {"status": done.status}

    def fail(self, event: dict[str, Any]) -> dict[str, Any]:
        run = self._run(event)
        error = event.get("error") or {}
        message = _failure_message(error)
        self.runs.put(
            run.model_copy(
                update={"status": "failed", "error": message, "finished_at": datetime.now(UTC)}
            )
        )
        return {"status": "failed"}


def _ids(run: AnalysisRun) -> dict[str, str]:
    return {"project_id": run.project_id, "run_id": run.id}


def _failure_message(error: dict[str, Any]) -> str:
    """Step Functions passes {Error, Cause}; Cause is often a JSON error from Lambda."""
    cause = error.get("Cause", "")
    with contextlib.suppress(TypeError, ValueError, AttributeError):
        cause = json.loads(cause).get("errorMessage", cause)
    return f"{error.get('Error', 'Error')}: {cause}".strip(": ")[:1000]


class Starter(Protocol):
    def start(self, run: AnalysisRun) -> None: ...


class StepFunctionsStarter:
    def __init__(self, state_machine_arn: str) -> None:
        self._arn = state_machine_arn
        self._sfn = boto3.client("stepfunctions")

    def start(self, run: AnalysisRun) -> None:
        self._sfn.start_execution(
            stateMachineArn=self._arn, name=run.id, input=json.dumps(_ids(run))
        )


class InlineStarter:
    """Runs every stage in order, synchronously. Local development and tests."""

    def __init__(self, pipeline: Pipeline) -> None:
        self._pipeline = pipeline

    def start(self, run: AnalysisRun) -> None:
        ids = _ids(run)
        try:
            items = self._pipeline.prepare(ids)["tables"]
            results = [self._pipeline.profile(item) for item in items]
            self._pipeline.finalize({**ids, "results": results})
        except Exception as error:
            self._pipeline.fail(
                {**ids, "error": {"Error": type(error).__name__, "Cause": str(error)}}
            )


class AlreadyRunning(Exception):
    pass


def start_run(
    runs: AnalysisRepository, starter: Starter, source: Source, budget_bytes: int
) -> AnalysisRun:
    if source.capture is None:
        raise ValueError(f"source {source.id} has no captured catalog yet")
    if any(r.status == "running" for r in runs.list(source.project_id, source.id)):
        raise AlreadyRunning(source.id)
    run = AnalysisRun(
        id=f"analysis-{datetime.now(UTC):%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}",
        project_id=source.project_id,
        source_id=source.id,
        catalog_key=source.capture.catalog_key,
        status="running",
        stage="queued",
        budget_bytes=budget_bytes,
        table_count=source.capture.table_count,
        started_at=datetime.now(UTC),
    )
    runs.put(run)
    try:
        starter.start(run)
    except Exception as error:
        runs.put(
            run.model_copy(
                update={
                    "status": "failed",
                    "error": f"could not start: {error}"[:1000],
                    "finished_at": datetime.now(UTC),
                }
            )
        )
        raise
    return runs.get(run.project_id, run.id) or run
