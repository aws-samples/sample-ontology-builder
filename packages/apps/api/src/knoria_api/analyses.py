"""Analysis runs of a source."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from application.analysis.analysis import AlreadyRunning, Starter, start_run
from application.analysis.analysis_store import AnalysisRepository, AnalysisRun, profile_key
from application.projects.access import Role, require, require_whole_data
from core.analysis.profile import TableProfile
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Artifacts, Sources, source_or_404

# The runs a page of a source's analyses holds. A run is one item where it is kept, at
# most 400 KB (DynamoDB's item limit; one of 202 tables was 129 KB): ten
# are at most 4 MB, under the 6 MB a Lambda answers (lambda_handler.LIMIT), however many
# runs the source has had.
RUNS_PAGE = 10


class AnalysisList(BaseModel):
    """A source's runs, newest first; `next`, when there are older ones, the `before` of
    the page that follows (knowledge_changes.ChangeList's paging)."""

    analyses: list[AnalysisRun]
    next: str | None = None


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
    if source.status == "importing":
        # Its import starts the analysis it needs, or (imported again) keeps the knowledge
        # it has: a run of the catalog before it would publish the tables as they were.
        raise HTTPException(409, "이 소스의 파일을 가져오는 중입니다. 끝난 뒤 다시 시도해 주세요.")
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
    limit: Annotated[int, Query(ge=1, le=RUNS_PAGE)] = RUNS_PAGE,
    before: str | None = None,
) -> AnalysisList:
    """The source's runs, newest first, `limit` at a time: the latest is the first of the
    first page; `before` (a page's `next`) the runs older than that one. A run by its id
    is GET /{run_id}."""
    # A run names, counts and describes every table of the source: raw source information.
    require_whole_data(projects, project_id, principal.sub)
    source_or_404(sources, project_id, source_id)
    # A latest-only poll loads one complete run plus its pagination lookahead.
    # Ordinary history reads retain all-run deadline settlement; latest-only reads
    # settle the selected runs through the same repository wrapper as GET by ID.
    found = (
        runs.list(project_id, source_id, limit=2)
        if limit == 1 and before is None
        else runs.list(project_id, source_id)
    )
    ordered = sorted(found, key=lambda r: (r.started_at, r.id), reverse=True)
    if before is not None:
        at = next((i for i, r in enumerate(ordered) if r.id == before), None)
        if at is None:
            raise HTTPException(404, "분석 기록을 찾을 수 없습니다.")
        ordered = ordered[at + 1 :]
    page = ordered[:limit]
    return AnalysisList(analyses=page, next=page[-1].id if len(ordered) > limit else None)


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
