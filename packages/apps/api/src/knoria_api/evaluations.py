"""Project reference cases and evaluations, run by the dedicated evaluation worker."""

from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Annotated, Any, Self, cast
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from adapters.execution.evaluations import execution_config
from application.knowledge.ablation import Ablation
from application.knowledge.change_review import conflicting_writes
from application.knowledge.evaluation_models import (
    DEFAULT_SCAN_BUDGET,
    MAX_SCAN_BUDGET,
    PAGE_SIZE,
    ChangeOutcome,
    EvaluationRun,
    EvaluationSummary,
    Name,
    ReferenceCase,
    ReferenceInput,
    ReferenceResult,
    RunStatus,
    check_day,
    summary,
)
from application.knowledge.evaluation_runner import AnswerPath, answer_path, execute
from application.knowledge.evaluation_store import EvaluationConflict, EvaluationRepository
from application.knowledge.evaluation_validation import validate_reference
from application.knowledge.impact_reading import impact_token
from application.knowledge.knowledge_store import same_knowledge
from application.projects.access import Role, require_whole_data
from application.questions.local_time import today_here
from application.questions.verified_reference import unpaired
from core.knowledge.edit import Change, EditError, apply_changes, minted
from knoria_api.auth import CurrentPrincipal
from knoria_api.knowledge_changes import checked_sources, pending_set
from knoria_api.knowledge_evidence import service as evidence_service
from knoria_api.projects import Repository as Projects

router = APIRouter(prefix="/projects/{project_id}/evaluations", tags=["evaluations"])


def repository(request: Request) -> EvaluationRepository:
    return cast(EvaluationRepository, request.app.state.evaluations)


Store = Annotated[EvaluationRepository, Depends(repository)]


def required_run(store: EvaluationRepository, project_id: str, run_id: str) -> EvaluationRun:
    run = store.get_run(project_id, run_id)
    if run is None:
        raise HTTPException(404, "평가 실행을 찾을 수 없습니다.")
    return run


class Cases(BaseModel):
    cases: list[ReferenceCase]
    next: str | None = None
    total: int = 0
    # Of these, the cases made by confirming an answer whose example was taken away
    # (verified_reference.unpaired).
    unpaired: list[str] = []


class UpdateCase(ReferenceInput):
    revision: int = Field(ge=1)


class Runs(BaseModel):
    runs: list[EvaluationSummary]


class StartEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_ids: list[Name] = Field(min_length=1, max_length=200)
    model_id: str = Field(default="", max_length=256)
    candidate_model_id: str = Field(default="", max_length=256)
    compare: bool = False
    changes: list[Change] = Field(default=[], max_length=100)
    applies: list[Name] = Field(default=[], max_length=100)
    base_version: int | None = None
    impact_token: str | None = None
    today: date | None = None
    case_revisions: dict[Name, int] = Field(default={}, max_length=200)
    max_scan_bytes: int = Field(default=DEFAULT_SCAN_BUDGET, ge=1, le=MAX_SCAN_BUDGET)
    max_model_usd: float | None = Field(default=None, gt=0, le=250, allow_inf_nan=False)
    # A stored prompt set to run instead of the deployed one (scripts/ops/prompts.py).
    prompt_set: str = Field(default="", pattern=r"^([0-9a-f]{64})?$")
    # Parts of the ontology's use its answers leave out, to measure their share
    # (application/knowledge/ablation.py). None by default.
    ablate: list[Ablation] = Field(default=[], max_length=3)

    @model_validator(mode="after")
    def bounded(self) -> Self:
        check_day(self.today)
        if set(self.case_revisions) - set(self.case_ids):
            raise ValueError("선택한 기준 질문의 revision만 지정하세요.")
        return self


class CaseLabel(BaseModel):
    id: str
    title: str
    question: str


class EvaluationRunPage(BaseModel):
    id: str
    project_id: str
    status: RunStatus
    base_version: int
    model_id: str
    candidate_model_id: str
    compare: bool
    today: date
    created_at: datetime
    revision: int
    impact_token: str
    fingerprint: str
    runtime: dict[str, str | int | bool]
    prompt_set: str = ""
    cancel_requested: bool
    summary: EvaluationSummary
    cases: list[CaseLabel]
    results: list[ReferenceResult]
    error: str
    next: int | None = None
    matched: int = 0


def run_page(
    run: EvaluationRun, offset: int = 0, outcome: ChangeOutcome | None = None
) -> EvaluationRunPage:
    matching = [r for r in run.results if outcome is None or r.change == outcome]
    results = matching[offset : offset + PAGE_SIZE]
    ids = {r.case_id for r in results}
    return EvaluationRunPage(
        **run.model_dump(exclude={"cases", "results"}),
        summary=summary(run),
        cases=[
            CaseLabel(id=c.id, title=c.title, question=c.question) for c in run.cases if c.id in ids
        ],
        results=results,
        next=offset + PAGE_SIZE if len(matching) > offset + PAGE_SIZE else None,
        matched=len(matching),
    )


def _validate_case(body: ReferenceInput) -> None:
    try:
        body.tables = validate_reference(body).tables
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


def _save(
    store: EvaluationRepository, case: ReferenceCase, expected: int, request: Request
) -> ReferenceCase:
    from knoria_api.evaluation_improvement_sources import remember_reference

    remember_reference(request.app.state, case.project_id, case.origin_document)
    try:
        store.save_case(case, expected)
    except EvaluationConflict as error:
        raise HTTPException(409, str(error)) from error
    return case


@router.get("/cases")
def list_cases(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: Projects,
    store: Store,
    before: Annotated[str, Query(max_length=240)] = "",
    words: Annotated[str, Query(max_length=4000)] = "",
    archived: bool = False,
) -> Cases:
    require_whole_data(projects, project_id, principal.sub)
    cases, following = store.case_page(project_id, before, words, archived)
    runner = getattr(request.app.state, "question_runner", None)
    alone, _ = unpaired(cases, runner.verified.list(project_id) if runner else [])
    return Cases(cases=cases, next=following, total=store.case_count(project_id), unpaired=alone)


@router.post("/cases", status_code=201)
def create_case(
    project_id: str,
    body: ReferenceInput,
    request: Request,
    principal: CurrentPrincipal,
    projects: Projects,
    store: Store,
) -> ReferenceCase:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    _validate_case(body)
    case = ReferenceCase(
        **body.model_dump(),
        id=f"case-{uuid4().hex}",
        project_id=project_id,
        revision=1,
        created_by=principal.sub,
        updated_by=principal.sub,
        updated_at=datetime.now(UTC),
    )
    return _save(store, case, 0, request)


@router.get("/cases/{case_id}")
def get_case(
    project_id: str, case_id: str, principal: CurrentPrincipal, projects: Projects, store: Store
) -> ReferenceCase:
    require_whole_data(projects, project_id, principal.sub)
    found = store.case(project_id, case_id)
    if found is None:
        raise HTTPException(404, "기준 질문을 찾을 수 없습니다.")
    return found


@router.put("/cases/{case_id}")
def update_case(
    project_id: str,
    case_id: str,
    body: UpdateCase,
    request: Request,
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
    return _save(store, case, body.revision, request)


@router.get("/cases/{case_id}/revisions")
def case_history(
    project_id: str,
    case_id: str,
    principal: CurrentPrincipal,
    projects: Projects,
    store: Store,
    before: Annotated[int, Query(ge=0)] = 0,
) -> Cases:
    require_whole_data(projects, project_id, principal.sub)
    if store.case(project_id, case_id) is None:
        raise HTTPException(404, "기준 질문을 찾을 수 없습니다.")
    cases = store.case_history(project_id, case_id, before)
    return Cases(cases=cases, next=str(cases[-1].revision) if len(cases) == PAGE_SIZE else None)


@router.get("/runs")
def list_runs(
    project_id: str, principal: CurrentPrincipal, projects: Projects, store: Store
) -> Runs:
    require_whole_data(projects, project_id, principal.sub)
    return Runs(runs=store.runs(project_id))


@router.get("/latest")
def latest_review(
    project_id: str,
    principal: CurrentPrincipal,
    projects: Projects,
    store: Store,
    token: Annotated[str, Query(max_length=128)],
) -> EvaluationRunPage | None:
    require_whole_data(projects, project_id, principal.sub)
    run = store.latest_review(project_id, token)
    return run_page(run) if run else None


@router.get("/runs/{run_id}")
def get_run(
    project_id: str,
    run_id: str,
    principal: CurrentPrincipal,
    projects: Projects,
    store: Store,
    offset: Annotated[int, Query(ge=0, le=200)] = 0,
    outcome: ChangeOutcome | None = None,
) -> EvaluationRunPage:
    require_whole_data(projects, project_id, principal.sub)
    run = store.get_run(project_id, run_id)
    if run is None:
        raise HTTPException(404, "평가 실행을 찾을 수 없습니다.")
    return run_page(run, offset, outcome)


def current_path(request: Request, project_id: str, user: str) -> AnswerPath:
    """How this deployment answers the project's questions now (a whole-data editor's):
    through the first-screen agent, or the data engine. A run's cases are answered so."""
    from knoria_api.chat_capabilities import project_agent_enabled

    return "agent" if project_agent_enabled(request.app, project_id, user) else "engine"


def dispatch(
    request: Request, background: BackgroundTasks, store: EvaluationRepository, run: EvaluationRun
) -> None:
    admission = getattr(request.state, "improvement_admission", None)
    if admission is not None:
        admission.append(run)
        return
    runner = request.app.state.question_runner
    if request.app.state.evaluation_start:
        try:
            request.app.state.evaluation_start(run.project_id, run.id)
        except Exception as error:
            message = "평가 작업을 시작하지 못했습니다."
            if store.fail_queued(run.project_id, run.id, message):
                raise HTTPException(503, message) from error
    else:
        background.add_task(
            execute,
            store,
            replace(runner, model_client=request.app.state.evaluation_model_client),
            run.project_id,
            run.id,
            request.app.state.evaluation_grader,
            agent=_agent(request) if answer_path(run) == "agent" else None,
            diagnostic_cleanup=request.app.state.json_manifest_delete,
        )


def _agent(request: Request) -> Any:
    """The agent answering here (no evaluation worker: local runs and tests)."""
    from knoria_api.evaluation_agent import EvaluationAgent

    return EvaluationAgent(request.app, request.app.state.connection_settings)


@router.post("/runs/{run_id}/cancel")
def cancel_run(
    project_id: str, run_id: str, principal: CurrentPrincipal, projects: Projects, store: Store
) -> EvaluationSummary:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    if store.get_run(project_id, run_id) is None:
        raise HTTPException(404, "평가 실행을 찾을 수 없습니다.")
    store.cancel(project_id, run_id)
    return summary(required_run(store, project_id, run_id))


@router.post("/runs/{run_id}/resume", status_code=202)
def resume_run(
    project_id: str,
    run_id: str,
    request: Request,
    background: BackgroundTasks,
    principal: CurrentPrincipal,
    projects: Projects,
    store: Store,
) -> EvaluationSummary:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    run = store.get_run(project_id, run_id)
    if run is None:
        raise HTTPException(404, "평가 실행을 찾을 수 없습니다.")
    if (
        run.fingerprint
        != execution_config(
            request.app.state.question_runner,
            request.app.state.connection_settings,
            current_path(request, project_id, principal.sub),
            run.prompt_set,
            run.ablate,
        )[0]
    ):
        raise HTTPException(409, "코드나 실행 설정이 바뀌었습니다. 새 평가를 시작하세요.")
    if run.scanned_bytes + run.unknown_bytes >= run.max_scan_bytes:
        raise HTTPException(409, "남은 스캔 예산이 없습니다. 새 평가를 시작하세요.")
    try:
        store.resume(project_id, run_id)
    except EvaluationConflict as error:
        raise HTTPException(409, str(error)) from error
    run = required_run(store, project_id, run_id)
    dispatch(request, background, store, run)
    return summary(run)


class IntendedResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=2000)]


@router.post("/runs/{run_id}/results/{case_id}/intended")
def intend_result(
    project_id: str,
    run_id: str,
    case_id: str,
    body: IntendedResult,
    principal: CurrentPrincipal,
    projects: Projects,
    store: Store,
) -> EvaluationSummary:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    if store.get_run(project_id, run_id) is None:
        raise HTTPException(404, "평가 실행을 찾을 수 없습니다.")
    try:
        store.review_result(project_id, run_id, case_id, body.revision, body.reason, principal.sub)
    except EvaluationConflict as error:
        raise HTTPException(409, str(error)) from error
    return summary(required_run(store, project_id, run_id))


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
    settings = request.app.state.connection_settings
    if settings.question_function_name and not request.app.state.evaluation_start:
        raise HTTPException(503, "평가 전용 실행기가 아직 연결되지 않았습니다.")
    try:
        snapshot = runner.snapshot(project_id)
    except LookupError as error:
        raise HTTPException(409, str(error)) from error
    if (
        body.base_version is not None
        and body.base_version != snapshot.version
        # A translation of the version it was asked on is the same knowledge.
        and not same_knowledge(request.app.state.knowledge, project_id, body.base_version)
    ):
        raise HTTPException(409, "지식 버전이 바뀌었습니다. 현재 지식에서 다시 평가하세요.")
    waiting = sorted(
        (
            pending_set(request.app.state.knowledge_changes, project_id, id)
            for id in dict.fromkeys(body.applies)
        ),
        key=lambda s: (s.created_at, s.id),
    )
    changes = [c for s in waiting for c in s.changes] + body.changes
    checked_sources(evidence_service(request), waiting)
    if len(changes) > 100:
        raise HTTPException(422, "한 번에 평가할 변경은 100개까지 선택하세요.")
    if conflicting_writes(snapshot, [], groups=[*[s.changes for s in waiting], body.changes]):
        raise HTTPException(409, "서로 다른 값을 쓰는 변경을 정리한 뒤 평가하세요.")
    token = impact_token(
        project_id,
        snapshot.version,
        changes,
        body.applies,
        source_revision=request.app.state.knowledge.source_revision(project_id),
    )
    if body.impact_token is not None and token != body.impact_token:
        raise HTTPException(409, "평가하려는 변경이 검토한 내용과 다릅니다.")
    try:
        # A link to a new meaning is measured with an id of its own (edit.minted): the
        # one it is recorded with is minted when it is proposed.
        changes = minted(snapshot, changes, by="evaluation", at=datetime.now(UTC))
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
        held_out: set[str] = getattr(request.state, "improvement_holdout", set())
        selected.append(
            case.model_copy(update={"purpose": "generalization"}) if id in held_out else case
        )
    model = body.model_id or runner.model_id
    candidate_model = body.candidate_model_id or model
    if any(m not in runner.choices for m in (model, candidate_model)):
        raise HTTPException(422, "프로젝트에서 허용한 모델을 선택하세요.")
    from adapters.persistence.prompt_sets import install
    from core.prompts import PromptSetError, available, live_id

    install()
    prompt_set = body.prompt_set or live_id()
    try:
        available(prompt_set)
    except PromptSetError as error:
        raise HTTPException(422, "저장된 프롬프트 세트를 찾을 수 없습니다.") from error
    ablate = sorted(set(body.ablate))
    fingerprint, runtime = execution_config(
        runner, settings, current_path(request, project_id, principal.sub), prompt_set, ablate
    )
    if getattr(request.state, "improvement_live", False):
        runtime["improvement_data_unfixed"] = True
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
        prompt_set=prompt_set,
        fingerprint=fingerprint,
        runtime=runtime,
        max_scan_bytes=body.max_scan_bytes,
        max_model_micros=int(body.max_model_usd * 1_000_000) if body.max_model_usd else None,
        ablate=ablate,
    )
    try:
        store.create_run(run)
    except EvaluationConflict as error:
        raise HTTPException(409, str(error)) from error
    dispatch(request, background, store, run)
    return summary(run)
