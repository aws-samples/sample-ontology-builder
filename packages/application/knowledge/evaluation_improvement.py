"""Improvement policy: frozen partitions, independent candidates, exact verification inputs."""

import re
import unicodedata
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from application.documents.proposal_review import meaning
from application.knowledge.evaluation_diagnostics import diagnose, split_cases
from application.knowledge.evaluation_improvement_models import (
    ImprovementReport,
    IndependentCandidate,
    Proposal,
    State,
    VerificationQuote,
)
from application.knowledge.evaluation_improvement_store import ImprovementStore
from application.knowledge.evaluation_models import EvaluationRun, ReferenceCase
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
    canonical = split_cases(run, reference_sources(store, run))
    if existing is not None:
        found = ImprovementReport.model_validate(existing[1])
        if (
            found.run_revision == run.revision
            and found.split.source_identities == canonical.source_identities
            and found.split.policy == canonical.policy
        ):
            return found
        # Never repartition after diagnostics or validation results become visible.
        # Add newly known content identities to the old assignments and exposure
        # keys. A newly discovered overlap invalidates independence, not history.
        split = found.split.model_copy(
            update={
                "policy": canonical.policy,
                "source_identities": canonical.source_identities,
                "unresolved_sources": canonical.unresolved_sources,
                "exposure_keys": {
                    group: sorted(
                        set(found.split.exposure_keys.get(group, []))
                        | {
                            token
                            for other, members in canonical.groups.items()
                            if set(ids) & set(members)
                            for token in [other, *canonical.exposure_keys[other]]
                        }
                    )
                    for group, ids in found.split.groups.items()
                },
            }
        )
    else:
        split = canonical
    value = diagnose(run, split, store.artifacts)
    try:
        store.put(
            run.project_id, key, value.model_dump(mode="json"), existing[0] if existing else None
        )
    except ExpansionConflict:
        return ImprovementReport.model_validate(store.require(run.project_id, key)[1])
    return value


def reference_sources(store: ImprovementStore, run: EvaluationRun) -> dict[str, list[str]]:
    """Server-recorded source identities, never expected answers or inferred meaning."""
    found = {}
    for origin in sorted({c.origin_document for c in run.cases if c.origin_document}):
        record = store.get(run.project_id, "REFERENCE:" + fingerprint(origin))
        found[origin] = sorted(record[1]["identities"]) if record else []
    return found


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
    exposed = holdout_exposed(store, run.project_id, diagnosis)
    if any(
        c.kind in {"term.add", "term.update"}
        and any(
            requester_term(text)
            for text in (
                [
                    c.term.term,
                    c.term.meaning,
                    *c.term.synonyms,
                    *(form.label for form in c.term.i18n.values()),
                ]
                if c.kind == "term.add"
                else [c.term, c.meaning or "", *(c.synonyms or [])]
            )
        )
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


def requester_term(value: str) -> bool:
    text = "".join(
        c
        for c in unicodedata.normalize("NFKC", value).casefold()
        if unicodedata.category(c) != "Cf"
    )
    text = re.sub(r"[-_()]", " ", text)
    return bool(
        re.search(
            r"(?<!\w)우리\s*(?:회사|기업|조직|고객|계정)"
            r"|(?<!\w)(?:당사|자사)(?=$|\W|소속|고객|계정|조직|기업|시스템"
            r"|(?:의|는|가|를|에서|에|와|도|만|로|에게)(?=$|\W))"
            r"|弊社|自社|当社"
            r"|\b(?:my|our|your|(?:the\s+)?(?:requester|user)['\u2019]s)\s*"
            r"(?:company|organization|organisation|business|tenant|account|customer)\b",
            text,
        )
    )


def exposure_keys(report: ImprovementReport, cases: list[str]) -> set[str]:
    return {
        key
        for group, ids in report.split.groups.items()
        if set(ids) & set(cases)
        for key in [group, *report.split.exposure_keys.get(group, [])]
    }


def holdout_exposed(
    store: ImprovementStore, project: str, report: ImprovementReport, owner: str = ""
) -> bool:
    for key in exposure_keys(report, report.split.holdout):
        item = store.get(project, f"EXPOSED:{key}")
        if item is not None:
            event = item[1]
            if not (
                owner
                and event.get("owner") == owner
                and event.get("use") == "verification"
                and not event.get("shared")
            ):
                return True
    return False


def expose(
    store: ImprovementStore,
    project: str,
    report: ImprovementReport,
    cases: list[str],
    use: str,
    owner: str = "",
) -> None:
    for group in exposure_keys(report, cases):
        key = f"EXPOSED:{group}"
        for attempt in range(5):
            existing = store.get(project, key)
            event = {
                "run_id": report.run_id,
                "use": use,
                "owner": owner,
                "at": datetime.now(UTC).isoformat(),
                "shared": False,
            }
            if existing is not None:
                event = existing[1]
                if event.get("shared") or (
                    owner and event.get("owner") == owner and event.get("use") == use
                ):
                    break
                event = {
                    **event,
                    "shared": True,
                    "last_run": report.run_id,
                    "last_owner": owner,
                    "last_use": use,
                }
            try:
                store.put(project, key, event, existing[0] if existing else None)
                break
            except ExpansionConflict:
                if attempt == 4:
                    raise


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
    states: dict[str, State] = {"defer": "deferred", "reject": "rejected", "reopen": "draft"}
    state = states[action]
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
    cases: list[ReferenceCase],
    token: str,
    source_revision: int,
    data_basis: dict[str, str | None],
    diagnosis: ImprovementReport,
    max_scan_bytes: int,
    max_model_usd: float,
    store: ImprovementStore,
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
    if len(revisions) > 85:
        blockers.append("verification_requires_multiple_runs")
    canonical = split_cases(origin, reference_sources(store, origin))
    if (
        diagnosis.split.source_identities != canonical.source_identities
        or diagnosis.split.policy != canonical.policy
    ):
        diagnosis = report(store, origin)
    unexposed = (
        bool(diagnosis.split.holdout)
        and not proposal.human_edited
        and not canonical.unresolved_sources
        and all(
            not (
                set(ids) & set(diagnosis.split.generation)
                and set(ids) & set(diagnosis.split.holdout)
            )
            for ids in canonical.groups.values()
        )
        and not holdout_exposed(
            store, proposal.project_id, diagnosis, f"{proposal.id}:{proposal.content_revision}"
        )
    )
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
    body: dict[str, Any] = {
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
