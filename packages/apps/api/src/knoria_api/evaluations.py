"""Project reference cases and evaluations, run by the existing question worker."""

from datetime import UTC, date, datetime
from typing import Annotated, cast
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from adapters.models.evaluation import grader
from application.knowledge.change_review import conflicting_writes
from application.knowledge.evaluation_models import (
    EvaluationRun,
    EvaluationSummary,
    ReferenceCase,
    ReferenceInput,
    summary,
)
from application.knowledge.evaluation_runner import execute
from application.knowledge.evaluation_store import EvaluationConflict, EvaluationRepository
from application.projects.access import Role, require_whole_data
from application.questions.local_time import today_here
from core.knowledge.edit import Change, EditError, apply_changes
from core.query.evaluate import NotReadOnly, read_only_tables
from knoria_api.auth import CurrentPrincipal
from knoria_api.knowledge_changes import impact_token, pending_set
from knoria_api.projects import Repository as Projects

router = APIRouter(prefix="/projects/{project_id}/evaluations", tags=["evaluations"])


def repository(request: Request) -> EvaluationRepository:
    return cast(EvaluationRepository, request.app.state.evaluations)


Store = Annotated[EvaluationRepository, Depends(repository)]


class Cases(BaseModel):
    cases: list[ReferenceCase]


class UpdateCase(ReferenceInput):
    revision: int = Field(ge=1)


class Runs(BaseModel):
    runs: list[EvaluationSummary]


class StartEvaluation(BaseModel):
    case_ids: list[str] = Field(min_length=1, max_length=200)
    model_id: str = ""
    candidate_model_id: str = ""
    compare: bool = False
    changes: list[Change] = Field(default=[], max_length=100)
    applies: list[str] = Field(default=[], max_length=100)
    base_version: int | None = None
    impact_token: str | None = None
    today: date | None = None
    case_revisions: dict[str, int] = {}


def _validate_case(body: ReferenceInput) -> None:
    tables = set(body.tables)
    for check in body.checks:
        if check.kind == "sql_result":
            try:
                found = read_only_tables(check.value)
                if not found:
                    raise HTTPException(422, "기준 SQL은 프로젝트의 테이블을 읽어야 합니다.")
                tables.update(found)
            except NotReadOnly as error:
                raise HTTPException(422, str(error)) from error
    body.tables = sorted(tables)


def _save(store: EvaluationRepository, case: ReferenceCase, expected: int) -> ReferenceCase:
    try:
        store.save_case(case, expected)
    except EvaluationConflict as error:
        raise HTTPException(409, str(error)) from error
    return case


@router.get("/cases")
def list_cases(
    project_id: str, principal: CurrentPrincipal, projects: Projects, store: Store
) -> Cases:
    require_whole_data(projects, project_id, principal.sub)
    return Cases(cases=store.cases(project_id))


@router.post("/cases", status_code=201)
def create_case(
    project_id: str,
    body: ReferenceInput,
    principal: CurrentPrincipal,
    projects: Projects,
    store: Store,
) -> ReferenceCase:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    _validate_case(body)
    if len(store.cases(project_id)) >= 1000:
        raise HTTPException(422, "프로젝트에는 기준 질문을 1,000개까지 등록할 수 있습니다.")
    case = ReferenceCase(
        **body.model_dump(),
        id=f"case-{uuid4().hex}",
        project_id=project_id,
        revision=1,
        created_by=principal.sub,
        updated_by=principal.sub,
        updated_at=datetime.now(UTC),
    )
    return _save(store, case, 0)


@router.put("/cases/{case_id}")
def update_case(
    project_id: str,
    case_id: str,
    body: UpdateCase,
    principal: CurrentPrincipal,
    projects: Projects,
    store: Store,
) -> ReferenceCase:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    old = store.case(project_id, case_id)
    if old is None:
        raise HTTPException(404, "기준 질문을 찾을 수 없습니다.")
    _validate_case(body)
    case = ReferenceCase(
        **body.model_dump(exclude={"revision"}),
        id=case_id,
        project_id=project_id,
        revision=body.revision + 1,
        created_by=old.created_by,
        updated_by=principal.sub,
        updated_at=datetime.now(UTC),
    )
    return _save(store, case, body.revision)


@router.get("/cases/{case_id}/revisions")
def case_history(
    project_id: str,
    case_id: str,
    principal: CurrentPrincipal,
    projects: Projects,
    store: Store,
) -> Cases:
    require_whole_data(projects, project_id, principal.sub)
    if store.case(project_id, case_id) is None:
        raise HTTPException(404, "기준 질문을 찾을 수 없습니다.")
    return Cases(cases=store.case_history(project_id, case_id))


@router.get("/runs")
def list_runs(
    project_id: str, principal: CurrentPrincipal, projects: Projects, store: Store
) -> Runs:
    require_whole_data(projects, project_id, principal.sub)
    return Runs(runs=store.runs(project_id))


@router.get("/runs/{run_id}")
def get_run(
    project_id: str,
    run_id: str,
    principal: CurrentPrincipal,
    projects: Projects,
    store: Store,
) -> EvaluationRun:
    require_whole_data(projects, project_id, principal.sub)
    run = store.get_run(project_id, run_id)
    if run is None:
        raise HTTPException(404, "평가 실행을 찾을 수 없습니다.")
    if run.status in {"queued", "running"}:
        elapsed = datetime.now(UTC) - (run.started_at or run.created_at)
        if elapsed.total_seconds() > 1200:
            run.status = "failed"
            run.error = "평가가 제한 시간 안에 끝나지 않았습니다. 완료된 사례만 확인할 수 있습니다."
    return run


@router.post("/runs", status_code=202)
def start_run(
    project_id: str,
    body: StartEvaluation,
    request: Request,
    background: BackgroundTasks,
    principal: CurrentPrincipal,
    projects: Projects,
    store: Store,
) -> EvaluationSummary:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    runner = request.app.state.question_runner
    try:
        snapshot = runner.snapshot(project_id)
    except LookupError as error:
        raise HTTPException(409, str(error)) from error
    if body.base_version is not None and body.base_version != snapshot.version:
        raise HTTPException(409, "지식 버전이 바뀌었습니다. 현재 지식에서 다시 평가하세요.")
    waiting = sorted(
        (
            pending_set(request.app.state.knowledge_changes, project_id, id)
            for id in set(body.applies)
        ),
        key=lambda s: s.created_at,
    )
    changes = [c for s in waiting for c in s.changes] + body.changes
    if conflicting_writes(snapshot, changes):
        raise HTTPException(409, "서로 다른 값을 쓰는 변경을 정리한 뒤 평가하세요.")
    token = impact_token(project_id, snapshot.version, changes, body.applies)
    if body.impact_token is not None and token != body.impact_token:
        raise HTTPException(409, "평가하려는 변경이 검토한 내용과 다릅니다.")
    try:
        apply_changes(snapshot, changes)
    except EditError as error:
        raise HTTPException(422, str(error)) from error
    selected = []
    for id in dict.fromkeys(body.case_ids):
        case = store.case(project_id, id)
        if case is None or case.archived:
            raise HTTPException(422, "선택한 기준 질문이 없거나 보관되었습니다.")
        if id in body.case_revisions and body.case_revisions[id] != case.revision:
            raise HTTPException(
                409, "기준 질문이 수정되었습니다. 현재 기준을 확인한 뒤 평가하세요."
            )
        selected.append(case)
    model = body.model_id or runner.model_id
    candidate_model = body.candidate_model_id or model
    if any(m not in runner.choices for m in (model, candidate_model)):
        raise HTTPException(422, "프로젝트에서 허용한 모델을 선택하세요.")
    run = EvaluationRun(
        id=f"eval-{datetime.now(UTC):%Y%m%d%H%M%S}-{uuid4().hex[:12]}",
        project_id=project_id,
        requested_by=principal.sub,
        created_at=datetime.now(UTC),
        base_version=snapshot.version,
        model_id=model,
        candidate_model_id=candidate_model,
        judge_model_id=runner.model_id,
        compare=body.compare or bool(changes) or candidate_model != model,
        changes=changes,
        applies=body.applies,
        impact_token=token,
        cases=selected,
        today=body.today or today_here(),
        commit=request.app.state.connection_settings.commit,
    )
    store.create_run(run)
    starter = request.app.state.evaluation_start
    if starter:
        try:
            starter(project_id, run.id)
        except Exception as error:
            message = "평가 작업을 시작하지 못했습니다."
            if store.fail_queued(project_id, run.id, message):
                raise HTTPException(503, message) from error
    else:
        background.add_task(
            execute,
            store,
            runner,
            project_id,
            run.id,
            grader(runner.model_client, runner.model_id),
        )
    return summary(run)
