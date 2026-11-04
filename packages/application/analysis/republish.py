"""Rebuild a candidate from saved analysis, keeping its observation identity.

A publication job owns a separate source reservation. It never impersonates a new
successful analysis, nor activates the candidate that it makes.
"""

import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from application.analysis.analysis import Pipeline
from application.analysis.analysis_store import AnalysisRepository, AnalysisRun
from application.analysis.deadlines import PIPELINE_DEADLINE, WORKER_TIMEOUT_SECONDS
from application.knowledge.knowledge_store import KnowledgeRepository
from application.projects.source_store import SourceRepository


class RepublishRefused(ValueError):
    pass


class PublicationStartRefused(RuntimeError):
    """The execution service definitively rejected the start; no worker can run."""


class PublicationJob(BaseModel):
    id: str
    project_id: str
    candidate: int
    # The active version when requested; the resulting KnowledgeVersion owns its actual base.
    base_version: int
    run_id: str
    source_id: str
    by: str
    created_at: datetime
    status: Literal["running", "succeeded", "failed"] = "running"
    version: int | None = None
    error: str = ""


class PublicationJobs(Protocol):
    def put(self, job: PublicationJob) -> None: ...
    def get(self, project: str, id: str) -> PublicationJob | None: ...
    def latest(self, project: str, candidate: int) -> PublicationJob | None: ...


class MemoryPublicationJobs:
    def __init__(self) -> None:
        self.items: dict[tuple[str, str], PublicationJob] = {}

    def put(self, job: PublicationJob) -> None:
        self.items[job.project_id, job.id] = job.model_copy(deep=True)

    def get(self, project: str, id: str) -> PublicationJob | None:
        found = self.items.get((project, id))
        return found.model_copy(deep=True) if found else None

    def latest(self, project: str, candidate: int) -> PublicationJob | None:
        return max(
            (
                j
                for j in self.items.values()
                if j.project_id == project and j.candidate == candidate
            ),
            key=lambda j: j.id,
            default=None,
        )


def job_prefix(candidate: int) -> str:
    return f"republish-{candidate:012d}-"


@dataclass
class Republish:
    jobs: PublicationJobs
    runs: AnalysisRepository
    sources: SourceRepository
    knowledge: KnowledgeRepository

    def _run(self, project: str, candidate: int) -> AnalysisRun:
        version = self.knowledge.get(project, candidate)
        run = self.runs.get(project, version.origin) if version else None
        if version is None or version.status != "candidate" or run is None:
            raise RepublishRefused("저장된 분석에서 만든 검토 후보만 다시 준비할 수 있습니다.")
        source = self.sources.get(project, run.source_id)
        if (
            run.status != "succeeded"
            or source is None
            or source.capture is None
            or source.capture.catalog_key != run.catalog_key
            or any(
                other.started_at > run.started_at and other.status == "succeeded"
                for other in self.runs.list(project, run.source_id)
            )
        ):
            raise RepublishRefused("소스나 분석이 바뀌었습니다. 최신 분석의 후보를 확인해 주세요.")
        return run

    def start(
        self,
        project: str,
        candidate: int,
        by: str,
        launch: Callable[[PublicationJob], None],
    ) -> PublicationJob:
        run = self._run(project, candidate)
        active = self.knowledge.active(project)
        if active is None:
            raise RepublishRefused("현재 적용된 지식이 없습니다.")
        now = datetime.now(UTC)
        job = PublicationJob(
            id=f"{job_prefix(candidate)}{now:%Y%m%d%H%M%S%f}-{uuid.uuid4().hex[:8]}",
            project_id=project,
            candidate=candidate,
            base_version=active.version,
            run_id=run.id,
            source_id=run.source_id,
            by=by,
            created_at=now,
        )
        reservation = run.model_copy(update={"id": job.id})
        self.runs.hold_source(reservation)
        try:
            # Capture or a newer analysis may have finished while the reservation was taken.
            self._run(project, candidate)
            self.jobs.put(job)
        except Exception:
            self.runs.release_source(reservation)
            raise
        # An ambiguous start failure may already have launched the worker. Keep the
        # reservation until the job ends or expires; never permit a concurrent rebuild.
        try:
            launch(job)
        except PublicationStartRefused:
            self.finish({"project_id": project, "job_id": job.id}, failed=True)
            raise
        return self.jobs.get(project, job.id) or job

    def latest(self, project: str, candidate: int) -> PublicationJob | None:
        job = self.jobs.latest(project, candidate)
        if (
            job
            and job.status == "running"
            and datetime.now(UTC) - job.created_at > PIPELINE_DEADLINE
        ):
            return job.model_copy(update={"status": "failed", "error": "job.deadline_passed"})
        return job

    def _job(self, event: dict[str, Any]) -> PublicationJob:
        job = self.jobs.get(event["project_id"], event["job_id"])
        if job is None:
            raise RepublishRefused("후보 준비 기록이 없습니다.")
        if job.status == "failed" or datetime.now(UTC) - job.created_at > PIPELINE_DEADLINE:
            raise RepublishRefused("후보 준비 작업이 끝났거나 기한이 지났습니다.")
        return job

    def publish(
        self,
        event: dict[str, Any],
        pipeline: Pipeline,
        remaining_s: Callable[[], float] = lambda: math.inf,
    ) -> dict[str, Any]:
        job = self._job(event)
        if job.version is not None:
            return {"version": job.version, "continue": False}
        # A Lambda can finish after its state machine times out. Do not start source
        # work close enough to the reservation's end that a later job could overlap it.
        latest_start = PIPELINE_DEADLINE - timedelta(seconds=WORKER_TIMEOUT_SECONDS + 60)
        if datetime.now(UTC) - job.created_at >= latest_start:
            raise RepublishRefused("후보 준비 기한 안에 새 검증을 시작할 시간이 부족합니다.")
        run = self.runs.get(job.project_id, job.run_id)
        if run is None or run.source_id != job.source_id:
            raise RepublishRefused("후보의 분석이 바뀌었습니다.")
        source = self.sources.get(job.project_id, job.source_id)
        if (
            source is None
            or source.capture is None
            or source.capture.catalog_key != run.catalog_key
        ):
            raise RepublishRefused("소스가 바뀌었습니다. 최신 분석을 확인해 주세요.")
        result = pipeline.publish(
            {
                "project_id": job.project_id,
                "run_id": job.run_id,
                "round": event.get("round", 0),
                "review_only": True,
                "publication_job_id": job.id,
            },
            remaining_s,
        )
        if not result["continue"]:
            self.jobs.put(job.model_copy(update={"version": result["version"]}))
        return result

    def finish(self, event: dict[str, Any], *, failed: bool = False) -> dict[str, Any]:
        job = self.jobs.get(event["project_id"], event["job_id"])
        if job is None:
            raise RepublishRefused("후보 준비 기록이 없습니다.")
        if job.status != "running":
            return {"status": job.status}
        if not failed and job.version is None:
            raise RepublishRefused("준비된 후보가 없습니다.")
        done = job.model_copy(
            update={
                "status": "failed" if failed else "succeeded",
                "error": "republish.failed" if failed else "",
            }
        )
        self.jobs.put(done)
        run = self.runs.get(job.project_id, job.run_id)
        if run is not None:
            self.runs.release_source(run.model_copy(update={"id": job.id}))
        return {"status": done.status}
