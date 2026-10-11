"""Analysis runs of a source."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from application.analysis.analysis import AlreadyRunning, Starter, start_run
from application.analysis.analysis_store import AnalysisRepository, AnalysisRun, profile_key
from application.projects.access import Role, require, require_whole_data
from core.analysis.profile import TableProfile
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Artifacts, Sources, source_or_404


class AnalysisList(BaseModel):
    analyses: list[AnalysisRun]


def _runs(request: Request) -> AnalysisRepository:
    kept: AnalysisRepository = request.app.state.analyses
    return kept


def _starter(request: Request) -> Starter:
    kept: Starter = request.app.state.analysis_starter
    return kept


def _default_budget(request: Request) -> int:
    kept: int = request.app.state.analysis_budget_bytes
    return kept


Runs = Annotated[AnalysisRepository, Depends(_runs)]
StarterDep = Annotated[Starter, Depends(_starter)]
DefaultBudget = Annotated[int, Depends(_default_budget)]

router = APIRouter(prefix="/projects/{project_id}/sources/{source_id}/analyses", tags=["analyses"])


@router.post("", status_code=202)
def start_analysis(
    request: Request,
    project_id: str,
    source_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    runs: Runs,
    starter: StarterDep,
    default_budget: DefaultBudget,
) -> AnalysisRun:
    require(projects, project_id, principal.sub, Role.EDITOR)
    source = source_or_404(sources, project_id, source_id)
    try:
        return start_run(
            runs, starter, source, default_budget, pin_context=request.app.state.source_context.pin
        )
    except AlreadyRunning as error:
        raise HTTPException(409, "이 소스의 분석이 이미 진행 중입니다.") from error


@router.get("")
def list_analyses(
    project_id: str,
    source_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    runs: Runs,
) -> AnalysisList:
    # A run names, counts and describes every table of the source: raw source information.
    require_whole_data(projects, project_id, principal.sub)
    source_or_404(sources, project_id, source_id)
    ordered = sorted(runs.list(project_id, source_id), key=lambda r: r.started_at, reverse=True)
    return AnalysisList(analyses=ordered)


def _run_or_404(
    runs: AnalysisRepository, project_id: str, source_id: str, run_id: str
) -> AnalysisRun:
    run = runs.get(project_id, run_id)
    if run is None or run.source_id != source_id:
        raise HTTPException(404, "분석 기록을 찾을 수 없습니다.")
    return run


@router.get("/{run_id}")
def get_analysis(
    project_id: str,
    source_id: str,
    run_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    runs: Runs,
) -> AnalysisRun:
    require_whole_data(projects, project_id, principal.sub)
    return _run_or_404(runs, project_id, source_id, run_id)


@router.get("/{run_id}/profiles/{database}/{table}")
def get_profile(
    project_id: str,
    source_id: str,
    run_id: str,
    database: str,
    table: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    runs: Runs,
    artifacts: Artifacts,
) -> TableProfile:
    require_whole_data(projects, project_id, principal.sub)
    run = _run_or_404(runs, project_id, source_id, run_id)
    if not any((t.database, t.table) == (database, table) for t in run.tables):
        raise HTTPException(404, "이 분석에 해당 테이블의 프로파일이 없습니다.")
    return TableProfile.model_validate_json(artifacts.get_json(profile_key(run, database, table)))
