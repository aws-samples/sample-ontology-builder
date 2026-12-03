from datetime import UTC, date, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.evaluation_diagnostics import diagnose, split_cases
from application.knowledge.evaluation_improvement import (
    draft,
    eligible,
    expose,
    mutate,
    quote,
    report,
)
from application.knowledge.evaluation_improvement_models import IndependentCandidate
from application.knowledge.evaluation_improvement_store import ImprovementStore
from application.knowledge.evaluation_models import (
    CheckResult,
    EvaluationAnswer,
    EvaluationCheck,
    EvaluationRun,
    ReferenceCase,
    ReferenceResult,
)
from application.knowledge.expansion_store import InMemoryExpansionRepository
from core.knowledge.edit import TermAdd
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.query.execution_trace import fingerprint


def run():
    now = datetime.now(UTC)
    cases = [
        ReferenceCase(
            id=word,
            project_id="p",
            title=f"SECRET_EXPECTED_{word}",
            question=f"What is {word}?",
            checks=[EvaluationCheck(kind="contains", value="SECRET GOLD answer")],
            created_by="owner",
            updated_at=now,
        )
        for word in ("alpha", "beta", "gamma", "delta")
    ]
    return EvaluationRun(
        id="evaluation",
        project_id="p",
        status="completed",
        requested_by="owner",
        created_at=now,
        base_version=1,
        model_id="model",
        candidate_model_id="model",
        today=date(2026, 10, 18),
        cases=cases,
        results=[
            ReferenceResult(
                case_id=c.id,
                revision=1,
                title=c.title,
                before=EvaluationAnswer(status="not_answerable", verdict="failed", checks=[]),
            )
            for c in cases
        ],
    )


def resources():
    store = ImprovementStore(InMemoryExpansionRepository(), InMemoryArtifactStore())
    known = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[],
        concepts=[],
        metrics=[],
        joins=[],
        code_domains=[],
    )
    candidate = IndependentCandidate(
        id="source",
        source_document="official",
        source_version=1,
        source_digest="digest",
        title="Definition",
        changes=[
            TermAdd(
                term=TermKnowledge(
                    term="Revenue",
                    meaning="Posted sales",
                    source="document:official#analysis-1/segment-0",
                    added_by="source",
                    added_at=datetime.now(UTC),
                )
            )
        ],
        requester_relative=False,
    )
    return store, known, candidate


def test_partition_and_generator_never_read_expected_or_derived_grader_hints():
    evaluation = run()
    split = split_cases(evaluation)
    evaluation.cases[0].checks[0].value = "Another hidden answer and derived filter hint"
    assert split_cases(evaluation) == split
    report = diagnose(evaluation, split, InMemoryArtifactStore())
    body = str([c.model_dump() for c in report.generation_cases])
    assert "SECRET" not in body and "hidden answer" not in body
    assert all(c.id not in split.holdout for c in report.generation_cases)
    assert all(d.certainty == "insufficient_evidence" for d in report.diagnoses)
    # Source/template siblings stay on one side, even with different questions.
    for case in evaluation.cases:
        case.origin_document = "one-workbook"
    assert not split_cases(evaluation).holdout


def test_rejected_candidate_stays_rejected_across_repeated_runs_and_no_pending_change_is_created():
    store, known, candidate = resources()
    evaluation = run()
    ids = split_cases(evaluation).generation
    first = draft(store, evaluation, known, 0, candidate, ids)
    rejected = mutate(store, "p", first.id, 1, "reject", "wrong business meaning", "owner")
    assert draft(store, evaluation, known, 0, candidate, ids).state == "rejected"
    assert rejected.revision == 2
    with pytest.raises(ValueError):
        draft(store, evaluation, known, 0, candidate, split_cases(evaluation).holdout)
    assert all("EVAL_IMPROVEMENT:" in key for _, key in store.rows._rows)


def test_validation_exposure_survives_new_runs_and_reworded_candidates():
    store, known, candidate = resources()
    evaluation = run()
    report = diagnose(evaluation, split_cases(evaluation), store.artifacts)
    expose(store, "p", report, report.split.holdout, "verification")
    candidate.changes[0].term.meaning = "A changed independently sourced definition"
    proposal = draft(store, evaluation, known, 0, candidate, report.split.generation)
    assert proposal.human_edited


def test_exact_verification_input_and_coverage_are_required_and_live_data_is_not_certified():
    store, known, candidate = resources()
    evaluation = run()
    split = split_cases(evaluation)
    proposal = draft(store, evaluation, known, 0, candidate, split.generation)
    report = diagnose(evaluation, split, store.artifacts)
    quotation = quote(
        proposal,
        evaluation,
        known,
        evaluation.cases,
        "token",
        0,
        {"source": None},
        report,
        1024,
        1.0,
        store,
    )
    assert "data_snapshot_unfixed" in quotation.blockers
    fixed = quotation.model_copy(update={"blockers": [], "data_basis": {"source": "fixed"}})
    verify = evaluation.model_copy(
        deep=True,
        update={
            "id": "verification",
            "compare": True,
            "changes": proposal.changes,
            "impact_token": "token",
            "max_model_micros": 1_000_000,
        },
    )
    for case in verify.cases:
        if case.id in split.holdout:
            case.purpose = "generalization"
    for result in verify.results:
        result.after = EvaluationAnswer(
            status="answered",
            verdict="passed",
            checks=[CheckResult(kind="contains", required=True, verdict="passed")],
        )
        result.change = "improved"
    assert eligible(proposal, verify, fixed) == []
    verify.applies = ["new-changeset-id"]
    assert "verification_input_mismatch" in eligible(proposal, verify, fixed)
    verify.applies = []
    verify.results.pop()
    assert "verification_incomplete" in eligible(proposal, verify, fixed)


def test_stored_evidence_not_grader_hint_determines_confirmed_observation():
    evaluation = run()
    store = InMemoryArtifactStore()
    case = evaluation.cases[0]
    body = {
        "project_id": "p",
        "run_id": evaluation.id,
        "case_id": case.id,
        "case_revision": 1,
        "answers": [{"status": "failed", "refusal": {"code": "scope.selection_mismatch"}}],
    }
    ref = f"projects/p/reference-evaluations/{evaluation.id}/diagnostics/{fingerprint(body)}.json"
    import json

    store.put_json(ref, json.dumps(body))
    evaluation.results[0].before.diagnostic_ref = ref
    report = diagnose(evaluation, split_cases(evaluation), store)
    assert report.diagnoses[0].certainty == "confirmed"
    assert report.diagnoses[0].primary_cause == "scope.selection_mismatch"


# Whether a word names the reader's own organization is the document reading's to say
# (StatementShape.requester_relative, carried on the candidate): the spellings the
# parametrized cases here listed were a word list's (우리 회사, 당사, our company), removed.
def test_a_customer_id_from_other_questions_cannot_define_our_company_globally():
    store, known, candidate = resources()
    evaluation = run()
    candidate.changes[0].term.term = "우리 회사"
    candidate.changes[0].term.meaning = "customer id from another reference question"
    candidate.requester_relative = True
    with pytest.raises(ValueError, match="질문자 소속"):
        draft(store, evaluation, known, 0, candidate, split_cases(evaluation).generation)


def test_a_term_its_reading_said_no_shape_of_waits_for_the_documents_new_reading():
    store, known, candidate = resources()
    evaluation = run()
    candidate.requester_relative = None
    with pytest.raises(ValueError, match="다시 분석"):
        draft(store, evaluation, known, 0, candidate, split_cases(evaluation).generation)


def test_normal_terms_containing_requester_syllables_remain_valid():
    store, known, candidate = resources()
    evaluation = run()
    candidate.changes[0].term.term = "당사자"
    candidate.changes[0].term.meaning = "해당사항이 없는 레코드를 구분하는 값이다."
    assert (
        draft(store, evaluation, known, 0, candidate, split_cases(evaluation).generation).state
        == "draft"
    )


def test_same_file_reimport_uses_one_partition_and_shared_exposure_keys():
    store, known, candidate = resources()
    evaluation = run()
    origins = ["evaluation-import:first/file", "evaluation-import:second/file"]
    for origin in origins:
        store.put(
            "p",
            "REFERENCE:" + fingerprint(origin),
            {"identities": ["document:" + origin, "sha256:" + "a" * 64]},
            None,
        )
    for i, case in enumerate(evaluation.cases):
        case.origin_document = origins[i // 2]
    diagnosis = report(store, evaluation)
    assert len(diagnosis.split.groups) == 1
    assert not diagnosis.split.holdout
    proposal = draft(store, evaluation, known, 0, candidate, diagnosis.split.generation)
    quotation = quote(
        proposal, evaluation, known, evaluation.cases, "token", 0, {}, diagnosis, 1024, 1, store
    )
    assert not quotation.holdout_unexposed
    # Different questions imported in a later run still carry the same exposure.
    later = evaluation.model_copy(deep=True, update={"id": "later"})
    later.cases = later.cases[2:]
    for case in later.cases:
        case.question += " independently worded"
    later_report = report(store, later)
    from application.knowledge.evaluation_improvement import exposure_keys

    assert any(
        store.get("p", "EXPOSED:" + key)
        for key in exposure_keys(later_report, later_report.split.generation)
    )


def test_late_source_identity_does_not_repartition_or_certify_an_old_split():
    store, known, candidate = resources()
    evaluation = run()
    origins = ["evaluation-import:first/file", "evaluation-import:second/file"]
    for i, case in enumerate(evaluation.cases):
        case.origin_document = origins[i // 2]
    previous = report(store, evaluation)
    assert previous.split.holdout
    proposal = draft(store, evaluation, known, 0, candidate, previous.split.generation)
    for origin in origins:
        store.put(
            "p", "REFERENCE:" + fingerprint(origin), {"identities": ["sha256:" + "a" * 64]}, None
        )
    current = report(store, evaluation)
    assert current.split.generation == previous.split.generation
    assert current.split.holdout == previous.split.holdout
    quotation = quote(
        proposal, evaluation, known, evaluation.cases, "token", 0, {}, current, 1024, 1, store
    )
    assert not quotation.holdout_unexposed
    assert "no_unexposed_holdout" in quotation.warnings


def test_different_known_files_keep_an_independent_holdout():
    store, known, candidate = resources()
    evaluation = run()
    for i, case in enumerate(evaluation.cases):
        case.origin_document = "A" if i < 2 else "B"
    for origin, digest in [("A", "a"), ("B", "b")]:
        store.put(
            "p", "REFERENCE:" + fingerprint(origin), {"identities": ["sha256:" + digest * 64]}, None
        )
    diagnosis = report(store, evaluation)
    proposal = draft(store, evaluation, known, 0, candidate, diagnosis.split.generation)
    quotation = quote(
        proposal, evaluation, known, evaluation.cases, "token", 0, {}, diagnosis, 1024, 1, store
    )
    assert len(diagnosis.split.holdout) == 2
    assert quotation.holdout_unexposed


def test_duplicate_questions_join_source_groups_transitively():
    evaluation = run()
    for i, case in enumerate(evaluation.cases):
        case.origin_document = "A" if i < 2 else "B"
    evaluation.cases[1].question = evaluation.cases[2].question
    split = split_cases(evaluation)
    assert not split.holdout
    assert len(split.groups) == 1


def test_holdout_exposure_is_live_and_only_own_verification_is_exempt():
    store, known, candidate = resources()
    evaluation = run()
    split = split_cases(evaluation)
    proposal = draft(store, evaluation, known, 0, candidate, split.generation)
    report = diagnose(evaluation, split, store.artifacts)

    def quotation():
        return quote(
            proposal, evaluation, known, evaluation.cases, "token", 0, {}, report, 1024, 1.0, store
        )

    first = quotation()
    assert first.holdout_unexposed
    expose(
        store,
        "p",
        report,
        split.holdout,
        "verification",
        f"{proposal.id}:{proposal.content_revision}",
    )
    assert quotation().digest == first.digest
    expose(store, "p", report, split.holdout, "generation", "another-proposal")
    assert not quotation().holdout_unexposed
    assert "no_unexposed_holdout" in quotation().warnings
