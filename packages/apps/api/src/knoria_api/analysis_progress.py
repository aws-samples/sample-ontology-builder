"""Bounded analysis progress, separate from the paginated analysis history."""

from datetime import datetime
from typing import Literal, cast

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from application.analysis.analysis_store import AnalysisRepository
from application.analysis.deadlines import PIPELINE_DEADLINE
from application.analysis.progress import AnalysisStepProgress, ProgressRepository
from application.knowledge.knowledge_store import KnowledgeRepository
from application.projects.access import require_whole_data
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo

router = APIRouter(prefix="/projects/{project_id}", tags=["analyses"])


class AnalysisProgress(BaseModel):
    run_id: str
    source_id: str
    status: Literal["running", "succeeded", "failed"]
    stage: str
    # False for an older worker/run. An absent observation is never "50%".
    observed: bool
    steps: list[AnalysisStepProgress]
    deadline_at: datetime
    knowledge_version: int | None
    publication: Literal["none", "candidate", "active", "superseded", "discarded", "unknown"]
    graph: Literal["none", "pending", "ready", "failed"]
    failed_tables: int
    partial_tables: int
    error: str


@router.get("/sources/{source_id}/analyses/{run_id}/progress")
def get_analysis_progress(
    request: Request,
    project_id: str,
    source_id: str,
    run_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> AnalysisProgress:
    require_whole_data(projects, project_id, principal.sub)
    runs = cast(AnalysisRepository, request.app.state.analyses)
    run = runs.get(project_id, run_id)
    if run is None or run.source_id != source_id:
        raise HTTPException(404, "분석 기록을 찾을 수 없습니다.")
    progress = cast(ProgressRepository, request.app.state.analysis_progress)
    knowledge = cast(KnowledgeRepository, request.app.state.knowledge)
    steps = progress.steps(project_id, run_id)
    result = AnalysisProgress(
        run_id=run.id,
        source_id=run.source_id,
        status=run.status,
        stage=run.stage,
        observed=bool(steps),
        steps=steps,
        deadline_at=run.started_at + PIPELINE_DEADLINE,
        knowledge_version=run.knowledge_version,
        publication="none" if run.knowledge_version is None else "unknown",
        graph="none",
        failed_tables=len(run.failed_tables),
        partial_tables=len(run.partial_tables),
        error=run.error,
    )
    if run.knowledge_version is not None:
        version = knowledge.get(project_id, run.knowledge_version)
        if version is not None:
            active = knowledge.active(project_id)
            if version.graph_loaded:
                result.graph = "ready"
            elif version.graph_error:
                result.graph = "failed"
            if version.status in ("candidate", "discarded"):
                result.publication = cast(Literal["candidate", "discarded"], version.status)
            else:
                result.publication = (
                    "active" if active and active.version == version.version else "superseded"
                )
                if result.graph == "none":
                    result.graph = "pending"
    return result
