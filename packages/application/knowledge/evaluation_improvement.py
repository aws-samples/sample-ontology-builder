"""Improvement policy: frozen partitions, independent candidates, exact verification inputs."""

from collections import Counter
from contextlib import suppress
from datetime import UTC, datetime

from application.documents.proposal_review import meaning
from application.knowledge.evaluation_diagnostics import diagnose, split_cases
from application.knowledge.evaluation_improvement_models import (
    ImprovementReport,
    IndependentCandidate,
    Proposal,
    VerificationQuote,
)
from application.knowledge.evaluation_improvement_store import ImprovementStore
from application.knowledge.evaluation_models import EvaluationRun
from application.knowledge.expansion_store import ExpansionConflict
from core.knowledge.edit import apply_changes
from core.knowledge.impact import reached
from core.knowledge.model import KnowledgeSnapshot
from core.query.execution_trace import fingerprint


def report(store: ImprovementStore, run: EvaluationRun) -> ImprovementReport:
    if run.status not in {"completed", "failed", "cancelled", "interrupted"}:
        raise ValueError("평가가 끝난 뒤 진단할 수 있습니다.")
    key = f"REPORT:{run.id}"
    existing = store.get(run.project_id, key)
    if existing is not None:
        found = ImprovementReport.model_validate(existing[1])
        if found.run_revision == run.revision:
            return found
        # Never repartition after diagnostics or validation results become visible.
        split = found.split
    else:
        split = split_cases(run)
    value = diagnose(run, split, store.artifacts)
    try:
        store.put(
            run.project_id, key, value.model_dump(mode="json"), existing[0] if existing else None
        )
    except ExpansionConflict:
        return ImprovementReport.model_validate(store.require(run.project_id, key)[1])
    return value


def draft(
    store: ImprovementStore,
    run: EvaluationRun,
    snapshot: KnowledgeSnapshot,
    source_revision: int,
    candidate: IndependentCandidate,
    case_ids: list[str],
) -> Proposal:
    diagnosis = report(store, run)
    if not set(case_ids) <= set(diagnosis.split.generation) or not case_ids:
        raise ValueError("생성용으로 고정한 문항만 제안에 사용할 수 있습니다.")
    if not candidate.changes:
        raise ValueError("독립된 원천의 변경 정의가 필요합니다.")
    exposed = any(
        store.get(run.project_id, f"EXPOSED:{group}") is not None
        for group, ids in diagnosis.split.groups.items()
        if set(ids) & set(diagnosis.split.holdout)
    )
    if any(
        c.kind in {"term.add", "term.update"}
        and "".join((c.term.term if c.kind == "term.add" else c.term).casefold().split())
        in {"우리회사", "ourcompany", "自社", "당사", "弊社"}
        for c in candidate.changes
    ):
        raise ValueError("질문자 소속은 프로젝트 공통 용어로 만들 수 없습니다.")
    apply_changes(snapshot, candidate.changes)
    digest = fingerprint([meaning(c) for c in candidate.changes])
    # Not keyed on score, run ID, wording or a measurement timestamp.
    id = fingerprint([run.project_id, candidate.source_document, digest])
    existing = store.get(run.project_id, f"PROPOSAL:{id}")
    if existing is not None:
        return Proposal.model_validate(existing[1])
    found = Proposal(
        id=id,
        project_id=run.project_id,
        origin_run_id=run.id,
        origin_run_revision=run.revision,
        base_version=snapshot.version,
        source_revision=source_revision,
        kind="knowledge",
        title=candidate.title,
        rationale="평가 정답과 독립된 문서의 기존 정의를 후보로 선택했습니다.",
        case_ids=case_ids,
        changes=candidate.changes,
        change_digest=digest,
        independent_sources=[candidate],
        generation_manifest=diagnosis.fingerprint,
        human_edited=exposed,
        updated_at=datetime.now(UTC),
    )
    store.put(run.project_id, f"PROPOSAL:{id}", found.model_dump(mode="json"), None)
    expose(store, run.project_id, diagnosis, case_ids, "generation")
    return found


def expose(
    store: ImprovementStore, project: str, report: ImprovementReport, cases: list[str], use: str
) -> None:
    for group, ids in report.split.groups.items():
        if not set(ids) & set(cases):
            continue
        key = f"EXPOSED:{group}"
        existing = store.get(project, key)
        if existing is None:
            with suppress(ExpansionConflict):
                store.put(project, key, {"run_id": report.run_id, "use": use}, None)


def mutate(
    store: ImprovementStore,
    project: str,
    id: str,
    revision: int,
    action: str,
    reason: str,
    user: str,
) -> Proposal:
    _, raw = store.require(project, f"PROPOSAL:{id}", revision)
    value = Proposal.model_validate(raw)
    if value.state in {"applying", "applied"}:
        raise ValueError("적용 중이거나 적용된 제안은 이 동작으로 바꿀 수 없습니다.")
    state = {"defer": "deferred", "reject": "rejected", "reopen": "draft"}[action]
    if value.state == "rejected" and action != "reopen":
        raise ValueError("거절한 제안을 먼저 다시 열어 주세요.")
    value.state, value.reason, value.decided_by = state, reason, user
    value.revision = revision + 1
    was_verified = bool(value.verification_id)
    value.verification_id, value.quote_digest = "", ""
    if action == "reopen":
        value.content_revision += 1
        value.human_edited |= was_verified
    value.updated_at = datetime.now(UTC)
    store.put(project, f"PROPOSAL:{id}", value.model_dump(mode="json"), revision)
    return value


def rebase(
    store: ImprovementStore,
    proposal: Proposal,
    run: EvaluationRun,
    snapshot: KnowledgeSnapshot,
    source_revision: int,
    user: str,
) -> Proposal:
    if proposal.state in {"rejected", "applying", "applied"}:
        raise ValueError("이 상태의 제안은 기준을 바꿀 수 없습니다.")
    apply_changes(snapshot, proposal.changes)
    diagnosis = report(store, run)
    previous = proposal.revision
    proposal = proposal.model_copy(deep=True)
    proposal.base_version, proposal.source_revision = snapshot.version, source_revision
    proposal.origin_run_id, proposal.origin_run_revision = run.id, run.revision
    proposal.generation_manifest = diagnosis.fingerprint
    proposal.case_ids = sorted(set(proposal.case_ids) & set(diagnosis.split.generation))
    if not proposal.case_ids:
        proposal.case_ids = diagnosis.split.generation
    proposal.human_edited = True
    proposal.state, proposal.verification_id, proposal.quote_digest = "draft", "", ""
    proposal.revision, proposal.content_revision = previous + 1, proposal.content_revision + 1
    proposal.decided_by, proposal.updated_at = user, datetime.now(UTC)
    store.put(
        proposal.project_id, f"PROPOSAL:{proposal.id}", proposal.model_dump(mode="json"), previous
    )
    return proposal


def quote(
    proposal: Proposal,
    origin: EvaluationRun,
    snapshot: KnowledgeSnapshot,
    cases: list,
    token: str,
    source_revision: int,
    data_basis: dict[str, str | None],
    diagnosis: ImprovementReport,
    max_scan_bytes: int,
    max_model_usd: float,
) -> VerificationQuote:
    changed = reached(snapshot, apply_changes(snapshot, proposal.changes))
    affected = {r.id for r in changed}
    broad = any(r.kind in {"term", "join", "code_list", "relation", "concept"} for r in changed)
    # Include all old passed and registered dependency cases. Controls don't replace them.
    passed = {r.case_id for r in origin.results if (r.after or r.before).verdict == "passed"}
    required = set(proposal.case_ids) | set(diagnosis.split.holdout) | passed
    required.update(
        c.id
        for c in cases
        if broad
        or any(r in affected or f"table:{r}" in affected for r in [*c.tables, *c.knowledge_refs])
    )
    controls = sorted(
        (c.id for c in cases if c.id not in required),
        key=lambda id: fingerprint([diagnosis.split.seed, id]),
    )[:10]
    required.update(controls)
    revisions = {c.id: c.revision for c in cases if c.id in required and not c.archived}
    blockers = []
    warnings = []
    if any(c.kind in {"term.add", "term.update"} for c in proposal.changes):
        warnings.append("project_term_scope")
    if set(revisions) != required:
        blockers.append("required_cases_missing")
    if any(revisions.get(c.id) != c.revision for c in origin.cases if c.id in required):
        blockers.append("reference_revision_changed")
    if len(revisions) > 90:
        blockers.append("verification_requires_multiple_runs")
    unexposed = bool(diagnosis.split.holdout) and not proposal.human_edited
    if not unexposed:
        warnings.append("no_unexposed_holdout")
    if (snapshot.tables and not data_basis) or any(v is None for v in data_basis.values()):
        blockers.append("data_snapshot_unfixed")
    if snapshot.version != proposal.base_version or source_revision != proposal.source_revision:
        blockers.append("knowledge_or_source_changed")
    if origin.revision != proposal.origin_run_revision:
        blockers.append("origin_run_changed")
    if proposal.state in {"rejected", "deferred", "applied", "applying"}:
        blockers.append("proposal_not_open")
    body = {
        "proposal_id": proposal.id,
        "proposal_revision": proposal.content_revision,
        "required_cases": revisions,
        "generation_cases": proposal.case_ids,
        "holdout_cases": diagnosis.split.holdout,
        "control_cases": controls,
        "impact_token": token,
        "source_revision": source_revision,
        "data_basis": data_basis,
        "blockers": blockers,
        "warnings": warnings,
        "holdout_unexposed": unexposed,
        "max_scan_bytes": max_scan_bytes,
        "max_model_usd": max_model_usd,
    }
    return VerificationQuote(**body, digest=fingerprint(body))


def eligible(proposal: Proposal, run: EvaluationRun, quote: VerificationQuote) -> list[str]:
    reasons = list(quote.blockers)
    if (
        run.status != "completed"
        or not run.compare
        or run.base_version != proposal.base_version
        or run.applies != proposal.applies
        or fingerprint([c.model_dump(mode="json") for c in run.changes])
        != fingerprint([c.model_dump(mode="json") for c in proposal.changes])
        or run.impact_token != quote.impact_token
        or run.model_id != run.candidate_model_id
        or run.max_model_micros != int(quote.max_model_usd * 1_000_000)
    ):
        reasons.append("verification_input_mismatch")
    if {c.id: c.revision for c in run.cases} != quote.required_cases:
        reasons.append("verification_coverage_mismatch")
    if any(c.purpose != "generalization" for c in run.cases if c.id in quote.holdout_cases):
        reasons.append("holdout_examples_enabled")
    if {r.case_id for r in run.results} != set(quote.required_cases):
        reasons.append("verification_incomplete")
    for result in run.results:
        if result.change in {"regressed", "changed"}:
            reasons.append("regression_unresolved")
        if (
            result.after is None
            or result.after.verdict != "passed"
            or result.after.status in {"failed", "cancelled"}
        ):
            reasons.append("verification_unverified")
        case = next((c for c in run.cases if c.id == result.case_id), None)
        if (
            case is None
            or result.after is None
            or (
                Counter(c.kind for c in case.checks if c.required)
                != Counter(c.kind for c in result.after.checks if c.required)
            )
        ):
            reasons.append("verification_checks_incomplete")
        # No generic intended override for a safety/status failure.
        if result.after and any(
            c.kind in {"status", "not_contains"} and c.verdict != "passed"
            for c in result.after.checks
            if c.required
        ):
            reasons.append("integrity_failure")
    return sorted(set(reasons))
