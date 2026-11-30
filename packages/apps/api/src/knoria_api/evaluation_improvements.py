"""Evaluation improvement workbench, separate from operational pending changes."""

from contextlib import suppress
from datetime import UTC, datetime
from typing import Any, Literal, cast

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from adapters.execution.evaluations import execution_config
from adapters.models.evaluation_diagnosis import cost_bound, diagnose_cases, request_for
from application.knowledge import evaluation_improvement as policy
from application.knowledge.change_store import new_change_set
from application.knowledge.evaluation_diagnostics import checked_artifact
from application.knowledge.evaluation_improvement_models import (
    Diagnosis,
    IndependentCandidate,
    Proposal,
    VerificationQuote,
)
from application.knowledge.evaluation_improvement_store import ImprovementStore
from application.knowledge.evaluation_publication import EvaluationPublication
from application.knowledge.expansion_store import ExpansionConflict
from application.knowledge.impact_reading import impact_token
from application.projects.access import Role, require_whole_data
from application.questions.calculation_reuse import data_revision
from core.query.execution_trace import fingerprint
from knoria_api.auth import CurrentPrincipal
from knoria_api.evaluation_improvement_sources import candidates, current_candidate, source_guards
from knoria_api.evaluation_review import EvaluationReceipt, checked_evaluation
from knoria_api.evaluations import (
    StartEvaluation,
    current_path,
    dispatch,
    required_run,
    start_run,
)
from knoria_api.knowledge_changes import (
    _published,
    _verify,
    applied_in,
    applied_once,
    reject_rolled_back,
)
from knoria_api.knowledge_evidence import service as evidence_service

router = APIRouter(prefix="/projects/{project_id}/evaluations/improvements", tags=["evaluations"])


def store_of(request: Request) -> ImprovementStore:
    return cast(ImprovementStore, request.app.state.evaluation_improvements)


def access(request: Request, project: str, user: str, write: bool = False) -> None:
    require_whole_data(
        request.app.state.projects, project, user, Role.EDITOR if write else Role.VIEWER
    )


def proposal_of(request: Request, project: str, id: str, revision: int | None = None) -> Proposal:
    try:
        _, body = store_of(request).require(project, f"PROPOSAL:{id}", revision)
        return Proposal.model_validate(body)
    except ExpansionConflict as error:
        raise HTTPException(409, str(error)) from error


class ReportPage(BaseModel):
    run_id: str
    run_revision: int
    generation_count: int
    holdout_count: int
    diagnoses: list[Diagnosis]
    next: int | None = None
    proposals: list[dict[str, Any]]
    proposal_next: str | None = None
    model_diagnosis: dict[str, Any] | None = None
    generation_case_ids: list[str]


@router.get("/runs/{run_id}")
def get_report(
    project_id: str,
    run_id: str,
    request: Request,
    principal: CurrentPrincipal,
    offset: int = Query(0, ge=0),
    proposal_after: str = Query("", max_length=240),
) -> ReportPage:
    access(request, project_id, principal.sub)
    run = required_run(request.app.state.evaluations, project_id, run_id)
    try:
        report = policy.report(store_of(request), run)
    except (ValueError, ExpansionConflict) as error:
        raise HTTPException(409, str(error)) from error
    proposals, following = store_of(request).page(project_id, "PROPOSAL:", proposal_after)
    return ReportPage(
        run_id=run.id,
        run_revision=run.revision,
        generation_count=len(report.split.generation),
        holdout_count=len(report.split.holdout),
        generation_case_ids=report.split.generation,
        diagnoses=report.diagnoses[offset : offset + 20],
        next=offset + 20 if offset + 20 < len(report.diagnoses) else None,
        proposals=proposals,
        proposal_next=following,
        model_diagnosis=report.model_diagnosis,
    )


class CandidatePage(BaseModel):
    candidates: list[IndependentCandidate]
    next: str | None = None


@router.get("/documents")
def candidate_documents(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    words: str = Query("", max_length=200),
    after: str = Query("", max_length=240),
) -> dict[str, Any]:
    access(request, project_id, principal.sub, True)
    documents = sorted(
        (
            d
            for d in request.app.state.document_reads.list(project_id)
            if d.analysis_version is not None
            and d.id > after
            and words.casefold() in (d.name + " " + (d.source.path if d.source else "")).casefold()
        ),
        key=lambda d: d.id,
    )
    return {
        "documents": [{"id": d.id, "name": d.name} for d in documents[:20]],
        "next": documents[19].id if len(documents) > 20 else None,
    }


@router.get("/candidates")
def list_candidates(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    document_id: str = Query(max_length=240),
    cursor: str = Query("", max_length=4000),
) -> CandidatePage:
    access(request, project_id, principal.sub, True)
    try:
        return CandidatePage(**candidates(request, project_id, principal.sub, document_id, cursor))
    except (LookupError, ValueError, ExpansionConflict) as error:
        raise HTTPException(409, str(error)) from error


class DraftInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(max_length=240)
    run_revision: int = Field(ge=1)
    document_id: str = Field(max_length=240)
    candidate_id: str = Field(max_length=240)
    cursor: str = Field(default="", max_length=4000)
    case_ids: list[str] = Field(min_length=1, max_length=200)


@router.post("/proposals")
def create_draft(
    project_id: str, body: DraftInput, request: Request, principal: CurrentPrincipal
) -> Proposal:
    access(request, project_id, principal.sub, True)
    state = request.app.state
    run = required_run(state.evaluations, project_id, body.run_id)
    if run.revision != body.run_revision:
        raise HTTPException(409, "평가 revision이 변경되었습니다.")
    offered = candidates(request, project_id, principal.sub, body.document_id, body.cursor)
    candidate = next((c for c in offered["candidates"] if c.id == body.candidate_id), None)
    if candidate is None:
        raise HTTPException(409, "현재 원천에서 확인한 후보를 다시 선택하세요.")
    try:
        return policy.draft(
            store_of(request),
            run,
            state.question_runner.snapshot(project_id),
            state.knowledge.source_revision(project_id),
            candidate,
            body.case_ids,
        )
    except (ValueError, ExpansionConflict) as error:
        raise HTTPException(409, str(error)) from error


@router.get("/proposals/{id}")
def get_proposal(
    project_id: str, id: str, request: Request, principal: CurrentPrincipal
) -> Proposal:
    access(request, project_id, principal.sub)
    return proposal_of(request, project_id, id)


@router.get("/proposals/{id}/history")
def proposal_history(
    project_id: str, id: str, request: Request, principal: CurrentPrincipal
) -> list[Proposal]:
    access(request, project_id, principal.sub)
    return [
        Proposal.model_validate(body)
        for body in store_of(request).history(project_id, f"PROPOSAL:{id}")
    ]


@router.get("/proposals/{id}/evidence")
def proposal_evidence(
    project_id: str, id: str, request: Request, principal: CurrentPrincipal
) -> list[dict[str, Any]]:
    access(request, project_id, principal.sub)
    proposal = proposal_of(request, project_id, id)
    result = []
    for source in proposal.independent_sources:
        current_candidate(request, project_id, principal.sub, source)
        evidence = request.app.state.source_knowledge.evidence(
            project_id, source.source_document, source.source_version, source.page, source.node_id
        )
        result.append(
            {
                "name": source.source_name,
                "version": source.source_version,
                "quotes": evidence["evidence"],
            }
        )
    return result


class DecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    action: Literal["defer", "reject", "reopen"]
    reason: str = Field(min_length=3, max_length=2000)


class RebaseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    run_id: str = Field(max_length=240)


@router.post("/proposals/{id}/rebase")
def rebase(
    project_id: str, id: str, body: RebaseInput, request: Request, principal: CurrentPrincipal
) -> Proposal:
    access(request, project_id, principal.sub, True)
    proposal = proposal_of(request, project_id, id, body.revision)
    for source in proposal.independent_sources:
        current_candidate(request, project_id, principal.sub, source)
    run = required_run(request.app.state.evaluations, project_id, body.run_id)
    try:
        result = policy.rebase(
            store_of(request),
            proposal,
            run,
            request.app.state.question_runner.snapshot(project_id),
            request.app.state.knowledge.source_revision(project_id),
            principal.sub,
        )
        if proposal.verification_id:
            request.app.state.evaluations.cancel(project_id, proposal.verification_id)
        return result
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@router.post("/proposals/{id}/decision")
def decision(
    project_id: str, id: str, body: DecisionInput, request: Request, principal: CurrentPrincipal
) -> Proposal:
    access(request, project_id, principal.sub, True)
    try:
        before = proposal_of(request, project_id, id, body.revision)
        result = policy.mutate(
            store_of(request),
            project_id,
            id,
            body.revision,
            body.action,
            body.reason,
            principal.sub,
        )
        if before.verification_id and body.action in {"defer", "reject"}:
            request.app.state.evaluations.cancel(project_id, before.verification_id)
        return result
    except (ValueError, ExpansionConflict) as error:
        raise HTTPException(409, str(error)) from error


def make_quote(
    request: Request, proposal: Proposal, max_scan: int, max_model_usd: float
) -> VerificationQuote:
    state, project = request.app.state, proposal.project_id
    run = required_run(state.evaluations, project, proposal.origin_run_id)
    report = policy.report(store_of(request), run)
    snapshot = state.question_runner.snapshot(project)
    source_revision = state.knowledge.source_revision(project)
    token = impact_token(
        project,
        snapshot.version,
        proposal.changes,
        proposal.applies,
        source_revision=source_revision,
    )
    basis = {s.id: data_revision(s) for s in state.sources.list(project)}
    return policy.quote(
        proposal,
        run,
        snapshot,
        state.evaluations.cases(project),
        token,
        source_revision,
        basis,
        report,
        max_scan,
        max_model_usd,
        store_of(request),
    )


@router.get("/proposals/{id}/quote")
def get_quote(
    project_id: str,
    id: str,
    request: Request,
    principal: CurrentPrincipal,
    max_scan_bytes: int = Query(10 * 1024**3, ge=1, le=100 * 1024**3),
    max_model_usd: float = Query(1, gt=0, le=250),
) -> VerificationQuote:
    access(request, project_id, principal.sub, True)
    return make_quote(request, proposal_of(request, project_id, id), max_scan_bytes, max_model_usd)


class VerifyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    quote_digest: str = Field(min_length=64, max_length=64)
    max_scan_bytes: int = Field(ge=1, le=100 * 1024**3)
    max_model_usd: float = Field(gt=0, le=250, allow_inf_nan=False)
    acknowledge_live_comparison: bool = False


@router.post("/proposals/{id}/verify")
def verify(
    project_id: str,
    id: str,
    body: VerifyInput,
    request: Request,
    principal: CurrentPrincipal,
    background: BackgroundTasks,
) -> Proposal:
    access(request, project_id, principal.sub, True)
    state, store = request.app.state, store_of(request)
    proposal = proposal_of(request, project_id, id, body.revision)
    if proposal.state == "verifying" and proposal.quote_digest == body.quote_digest:
        return proposal
    if proposal.state in {"verifying", "verified"}:
        raise HTTPException(
            409, "기존 검증을 확인하거나 기준을 다시 검토한 뒤 새 검증을 시작하세요."
        )
    quotation = make_quote(request, proposal, body.max_scan_bytes, body.max_model_usd)
    start_blockers = [b for b in quotation.blockers if b != "data_snapshot_unfixed"]
    if "data_snapshot_unfixed" in quotation.blockers and not body.acknowledge_live_comparison:
        start_blockers.append("data_snapshot_unfixed")
    if quotation.digest != body.quote_digest or start_blockers:
        raise HTTPException(
            409,
            {
                "message": "검증 조건을 다시 확인하세요.",
                "blockers": start_blockers,
            },
        )
    for source in proposal.independent_sources:
        current_candidate(request, project_id, principal.sub, source)
    old = required_run(state.evaluations, project_id, proposal.origin_run_id)
    policy.expose(
        store,
        project_id,
        policy.report(store, old),
        quotation.holdout_cases,
        "verification",
        f"{proposal.id}:{proposal.content_revision}",
    )
    quote_key = f"QUOTE:{id}:{proposal.content_revision}"
    prior_quote = store.get(project_id, quote_key)
    if prior_quote is not None and prior_quote[1]["digest"] != quotation.digest:
        raise HTTPException(409, "검증 조건이 바뀌었습니다. 기준을 다시 검토하세요.")
    # Claim before starting a paid job. Subsequent retries cannot start a second one.
    proposal.state, proposal.quote_digest = "verifying", quotation.digest
    proposal.required_cases = quotation.required_cases
    proposal.revision += 1
    store.put(project_id, f"PROPOSAL:{id}", proposal.model_dump(mode="json"), body.revision)
    if prior_quote is None:
        store.put(project_id, quote_key, quotation.model_dump(mode="json"), None)
    # Capture the dispatch to bind the run before execution can complete.
    deferred = BackgroundTasks()
    request.state.improvement_admission = []
    request.state.improvement_holdout = set(quotation.holdout_cases)
    request.state.improvement_live = "data_snapshot_unfixed" in quotation.blockers
    try:
        result = start_run(
            project_id,
            StartEvaluation(
                case_ids=list(quotation.required_cases),
                case_revisions=quotation.required_cases,
                model_id=old.model_id,
                candidate_model_id=old.model_id,
                compare=True,
                changes=proposal.changes,
                applies=proposal.applies,
                base_version=proposal.base_version,
                impact_token=quotation.impact_token,
                today=old.today,
                max_scan_bytes=body.max_scan_bytes,
                max_model_usd=body.max_model_usd,
            ),
            request,
            deferred,
            principal,
            state.projects,
            state.evaluations,
        )
        proposal.verification_id = result.id
        revision = proposal.revision
        proposal.revision += 1
        store.put(project_id, f"PROPOSAL:{id}", proposal.model_dump(mode="json"), revision)
        admitted = list(request.state.improvement_admission)
        del request.state.improvement_admission
        del request.state.improvement_holdout
        del request.state.improvement_live
        for evaluation in admitted:
            dispatch(request, background, state.evaluations, evaluation)
        background.tasks.extend(deferred.tasks)
        return proposal
    except Exception:
        # Keep the claimed state when admission outcome is unknown; do not retry a
        # possibly admitted paid evaluation under a new identity.
        for evaluation in getattr(request.state, "improvement_admission", []):
            state.evaluations.cancel(project_id, evaluation.id)
        if hasattr(request.state, "improvement_admission"):
            del request.state.improvement_admission
        if hasattr(request.state, "improvement_holdout"):
            del request.state.improvement_holdout
        if hasattr(request.state, "improvement_live"):
            del request.state.improvement_live
        if not proposal.verification_id:
            previous = proposal.revision
            proposal.state, proposal.revision = "draft", previous + 1
            with suppress(ExpansionConflict):
                store.put(project_id, f"PROPOSAL:{id}", proposal.model_dump(mode="json"), previous)
        raise


class VerificationStatus(BaseModel):
    proposal: Proposal
    blockers: list[str]
    evaluation_id: str
    evaluation_revision: int | None = None
    independent_cases: int = 0
    warnings: list[str] = []
    model_cost_usd: float | None = None
    model_unknown_usd: float | None = None


@router.get("/proposals/{id}/verification")
def verification(
    project_id: str, id: str, request: Request, principal: CurrentPrincipal
) -> VerificationStatus:
    access(request, project_id, principal.sub)
    proposal = proposal_of(request, project_id, id)
    if not proposal.verification_id:
        return VerificationStatus(proposal=proposal, blockers=["not_verified"], evaluation_id="")
    run = required_run(request.app.state.evaluations, project_id, proposal.verification_id)
    _, raw = store_of(request).require(project_id, f"QUOTE:{id}:{proposal.content_revision}")
    quotation = VerificationQuote.model_validate(raw)
    fresh = make_quote(request, proposal, quotation.max_scan_bytes, quotation.max_model_usd)
    blockers = policy.eligible(proposal, run, quotation)
    if (
        run.fingerprint
        != execution_config(
            request.app.state.question_runner,
            request.app.state.connection_settings,
            current_path(request, project_id, run.requested_by),
            run.prompt_set,
            run.ablate,
        )[0]
    ):
        blockers.append("execution_config_changed")
    if (
        run.model_id not in request.app.state.question_runner.choices
        or run.candidate_model_id not in request.app.state.question_runner.choices
        or run.judge_model_id != request.app.state.question_runner.model_id
    ):
        blockers.append("execution_model_changed")
    if fresh.digest != quotation.digest:
        blockers.append("verification_premises_changed")
    for result in run.results:
        readings = []
        for answer in (result.before, result.after):
            try:
                if answer is None or not answer.diagnostic_ref:
                    raise ValueError("missing")
                evidence = checked_artifact(
                    request.app.state.artifacts, project_id, run.id, answer.diagnostic_ref
                )
                if evidence["data_basis"] != quotation.data_basis:
                    blockers.append("data_changed_during_verification")
                for actual in evidence.get("answers", []):
                    if (actual.get("refusal") or {}).get("code") in {
                        "scope.policy_mismatch",
                        "scope.selection_mismatch",
                        "plan.crash",
                    }:
                        blockers.append("integrity_failure")
                readings.append(evidence["pins"])
            except ValueError, KeyError:
                blockers.append("execution_evidence_missing")
        if len(readings) == 2 and readings[0] != readings[1]:
            blockers.append("verification_pins_changed")
    if not blockers:
        proposal = proposal.model_copy(update={"state": "verified"})
    return VerificationStatus(
        proposal=proposal,
        blockers=sorted(set(blockers)),
        evaluation_id=run.id,
        evaluation_revision=run.revision,
        independent_cases=len(quotation.holdout_cases)
        if not blockers and quotation.holdout_unexposed
        else 0,
        warnings=quotation.warnings,
        model_cost_usd=run.model_spent_micros / 1_000_000 if run.model_spent_micros else None,
        model_unknown_usd=(run.model_unknown_micros + run.model_reserved_micros) / 1_000_000
        if run.model_unknown_micros + run.model_reserved_micros or run.model_spent_micros
        else None,
    )


class ImprovementApplyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    evaluation_id: str
    evaluation_revision: int = Field(ge=1)
    confirm_project_scope: bool = False


@router.post("/proposals/{id}/apply")
def apply_proposal(
    project_id: str,
    id: str,
    body: ImprovementApplyInput,
    request: Request,
    principal: CurrentPrincipal,
) -> Proposal:
    access(request, project_id, principal.sub, True)
    state, store = request.app.state, store_of(request)
    proposal = proposal_of(request, project_id, id)
    change_id = f"eval-improvement-{proposal.id}-{proposal.content_revision}"
    current = applied_in(state.knowledge, project_id)
    reject_rolled_back(state.knowledge, project_id, [change_id], current)
    if proposal.state == "applied":
        return proposal
    # An earlier publish can have succeeded even if its final header write failed.
    applied = current.get(change_id)
    if applied is not None and proposal.state in {"applying", "applied"}:
        if proposal.state == "applying":
            before = proposal.revision
            proposal.state, proposal.applied_version, proposal.changeset_id = (
                "applied",
                applied,
                change_id,
            )
            proposal.revision += 1
            store.put(project_id, f"PROPOSAL:{id}", proposal.model_dump(mode="json"), before)
        return proposal
    if proposal.revision != body.revision or proposal.state not in {"verifying", "verified"}:
        raise HTTPException(409, "제안 상태나 revision이 변경되었습니다.")
    exposure_key = "EVAL_IMPROVEMENT:EXPOSURE_REVISION"
    exposure = store.rows.get(project_id, exposure_key)
    exposure_revision = exposure.revision if exposure else 0
    checked = verification(project_id, id, request, principal)
    if "project_term_scope" in checked.warnings and not body.confirm_project_scope:
        raise HTTPException(409, "이 정의를 프로젝트 용어로 사용할 범위를 먼저 확인하세요.")
    if checked.blockers or (checked.evaluation_id, checked.evaluation_revision) != (
        body.evaluation_id,
        body.evaluation_revision,
    ):
        raise HTTPException(
            409, {"message": "적용 가능한 검증이 필요합니다.", "blockers": checked.blockers}
        )
    reference_revision = state.evaluations.reference_revision(project_id)
    for source in proposal.independent_sources:
        current_candidate(request, project_id, principal.sub, source)
    _, raw = store.require(project_id, f"QUOTE:{id}:{proposal.content_revision}")
    quotation = VerificationQuote.model_validate(raw)
    checked_evaluation(
        request,
        project_id,
        quotation.impact_token,
        EvaluationReceipt(
            evaluation_id=body.evaluation_id,
            evaluation_revision=body.evaluation_revision,
        ),
    )
    guarded_sources = source_guards(
        request, project_id, principal.sub, proposal.independent_sources
    )
    proposal.state, proposal.revision = "applying", proposal.revision + 1
    store.put(project_id, f"PROPOSAL:{id}", proposal.model_dump(mode="json"), body.revision)
    change = new_change_set(
        project_id,
        proposal.changes,
        title=proposal.title,
        author=principal.sub,
        base_version=proposal.base_version,
        origin=f"document:{proposal.independent_sources[0].source_document}",
        evidence=[r for s in proposal.independent_sources for r in s.evidence_refs],
        evidence_by_change={
            i: [r for s in proposal.independent_sources for r in s.evidence_refs]
            for i in range(len(proposal.changes))
        },
    ).model_copy(update={"id": change_id})
    publishing = EvaluationPublication(
        state.knowledge,
        {f"EVAL_IMPROVEMENT:PROPOSAL:{id}": proposal.revision, exposure_key: exposure_revision}
        | guarded_sources.registry,
        {f"EVALRUN#{body.evaluation_id}": body.evaluation_revision}
        | {"EVALMETA#references": reference_revision}
        | {f"EVALCASE#{case}": rev for case, rev in quotation.required_cases.items()},
        guarded_sources.documents,
        guarded_sources.rejections,
    )
    try:
        [done] = applied_once(
            _published(request),
            publishing,
            state.artifacts,
            [change],
            principal.sub,
            _verify(request, state.projects, project_id, principal.sub),
            expected_base=proposal.base_version,
            evidence_review=evidence_service(request),
            source_revision=proposal.source_revision,
        )
    except Exception:
        if change_id not in applied_in(state.knowledge, project_id):
            revision = proposal.revision
            proposal.state, proposal.revision = "verifying", revision + 1
            with suppress(ExpansionConflict):
                store.put(project_id, f"PROPOSAL:{id}", proposal.model_dump(mode="json"), revision)
        raise
    state.knowledge_changes.put(done)  # Applied only; no legacy pending bypass.
    previous = proposal.revision
    proposal.state, proposal.changeset_id = "applied", done.id
    proposal.applied_version = done.applied_version
    proposal.decided_by, proposal.updated_at = principal.sub, datetime.now(UTC)
    if body.confirm_project_scope:
        proposal.reason = "독립 문서의 정의를 프로젝트 용어 범위에 적용한다고 확인했습니다."
    proposal.revision += 1
    store.put(project_id, f"PROPOSAL:{id}", proposal.model_dump(mode="json"), previous)
    return proposal


class ModelInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_revision: int = Field(ge=1)
    case_ids: list[str] = Field(min_length=1, max_length=5)
    max_usd: float = Field(gt=0, le=1, allow_inf_nan=False)
    retry: bool = False


@router.post("/runs/{run_id}/model-diagnosis")
def model_diagnosis(
    project_id: str, run_id: str, body: ModelInput, request: Request, principal: CurrentPrincipal
) -> dict[str, Any]:
    access(request, project_id, principal.sub, True)
    state, store = request.app.state, store_of(request)
    run = required_run(state.evaluations, project_id, run_id)
    if run.revision != body.run_revision:
        raise HTTPException(409, "평가 revision이 바뀌었습니다.")
    report = policy.report(store, run)
    selected = [c for c in report.generation_cases if c.id in body.case_ids]
    if {c.id for c in selected} != set(body.case_ids):
        raise HTTPException(422, "비공개 검증 문항은 모델 진단 입력으로 사용할 수 없습니다.")
    model = state.question_runner.model_id
    request_body = request_for(selected, model)
    maximum = cost_bound(request_body)
    if maximum > body.max_usd:
        raise HTTPException(422, "이 입력의 보수적 호출 상한이 지정한 예산을 넘습니다.")
    key = "MODEL:" + fingerprint([report.fingerprint, request_body])
    existing = store.get(project_id, key)
    unknown = 0.0
    if existing is not None:
        if existing[1]["state"] == "completed":
            return cast(dict[str, Any], existing[1]["result"])
        if existing[1]["state"] != "failed" or not body.retry:
            raise HTTPException(409, "실행 중이거나 비용을 확인하지 못한 진단입니다.")
        unknown = float(existing[1].get("unknown_usd", 0))
        if unknown + maximum > body.max_usd:
            raise HTTPException(422, "이전 미확정 비용까지 포함하면 지정한 상한을 넘습니다.")
    job_revision = store.put(
        project_id,
        key,
        {"state": "running", "reserved_usd": maximum, "unknown_usd": unknown, "run_id": run_id},
        existing[0] if existing else None,
    )
    policy.expose(store, project_id, report, body.case_ids, "model_diagnosis")
    try:
        result = diagnose_cases(selected, model, getattr(state, "improvement_model_client", None))
        result["unknown_usd"] = unknown
        access(request, project_id, principal.sub, True)
        if required_run(state.evaluations, project_id, run_id).revision != run.revision:
            raise ValueError("진단 중 평가가 변경되었습니다.")
        store.put(
            project_id,
            key,
            {
                "state": "completed",
                "reserved_usd": 0,
                "result": result,
                "run_id": run_id,
            },
            job_revision,
        )
        with suppress(ExpansionConflict):
            revision, latest = store.require(project_id, f"REPORT:{run_id}")
            if latest["fingerprint"] == report.fingerprint:
                previous = latest.get("model_diagnosis") or {}
                combined = {d["case_id"]: d for d in previous.get("diagnoses", [])}
                combined.update({d["case_id"]: d for d in result["diagnoses"]})
                batches = [
                    *previous.get("batches", []),
                    {k: result[k] for k in ("input_digest", "usage", "usd")},
                ]
                latest["model_diagnosis"] = result | {
                    "diagnoses": list(combined.values()),
                    "batches": batches,
                    "usd": sum(b["usd"] for b in batches)
                    if all(b["usd"] is not None for b in batches)
                    else None,
                    "usage": None,  # per-call usage is kept in batches, not double-counted
                }
                store.put(project_id, f"REPORT:{run_id}", latest, revision)
        return result
    except Exception:
        store.put(
            project_id,
            key,
            {
                "state": "failed",
                "unknown_usd": unknown + maximum,
                "run_id": run_id,
            },
            job_revision,
        )
        raise
