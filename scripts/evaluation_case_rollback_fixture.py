"""Reference cases, inputs, checkpoints and comparison results read by an older release.

Accepted ask-backs stay beside strict case models. The exact result digest accompanies
the original digest, which older readers keep when they rewrite a checkpoint or result.
"""

from datetime import datetime
from typing import Any

PROJECT = "project-rollback-cases"
CASE = "case-rollback-accepts"
RUN = "run-rollback-accepts"
IMPORT = "import-rollback-accepts"
QUESTION = "지역별 매출은?"


def write(table: str, artifacts: Any, at: datetime) -> dict[str, Any]:
    from adapters.persistence.evaluation_import_store import DynamoImportRepository
    from adapters.persistence.evaluation_store import DynamoEvaluationRepository
    from application.knowledge.evaluation_import_models import (
        DraftReference,
        ImportDraft,
        ImportSession,
    )
    from application.knowledge.evaluation_models import (
        CaseProgress,
        EvaluationAnswer,
        EvaluationCheck,
        EvaluationRun,
        ReferenceCase,
        ReferenceResult,
    )
    from application.knowledge.evaluation_results import answer_digest, exact_answer_digest
    from core.analysis.athena import QueryResult
    from core.query.answer import Answer

    accepts = ["지역", "기간"]
    case = ReferenceCase(
        id=CASE,
        project_id=PROJECT,
        title=QUESTION,
        question=QUESTION,
        checks=[EvaluationCheck(kind="contains", value="123")],
        accepts_clarification=accepts,
        created_by="owner",
        updated_at=at,
    )
    store = DynamoEvaluationRepository(table, artifacts)
    store.save_case(case, 0)
    store.create_run(
        EvaluationRun(
            id=RUN,
            project_id=PROJECT,
            requested_by="owner",
            created_at=at,
            base_version=1,
            model_id="model",
            candidate_model_id="model",
            cases=[case],
            today=at.date(),
        )
    )
    assert store.claim_run(PROJECT, RUN)
    run = store.get_run(PROJECT, RUN)
    assert run is not None

    def evaluated(value: str) -> EvaluationAnswer:
        result = QueryResult(["code"], [[value]], 0, types=("varchar",))
        answer = Answer(question=QUESTION, status="answered", knowledge_version=1)
        return EvaluationAnswer(
            status="answered",
            columns=result.columns,
            rows=result.rows,
            total_rows=1,
            row_lower_bound=1,
            verdict="passed",
            result_digest=answer_digest(answer, result),
            exact_result_digest=exact_answer_digest(answer, result),
        )

    before, after = evaluated("00123"), evaluated("123")
    assert before.result_digest == after.result_digest
    assert before.exact_result_digest != after.exact_result_digest
    store.save_checkpoint(run, CASE, CaseProgress(before=before))
    store.save_result(
        run,
        ReferenceResult(
            case_id=CASE,
            revision=case.revision,
            title=QUESTION,
            before=before,
            after=after,
            change="changed",
            observed_change="changed",
        ),
    )
    DynamoImportRepository(table, artifacts).save(
        ImportSession(
            id=IMPORT,
            project_id=PROJECT,
            user="owner",
            created_at=at,
            updated_at=at,
            drafts=[
                ImportDraft(
                    id="draft",
                    reference=DraftReference(question=QUESTION, accepts_clarification=accepts),
                )
            ],
        ),
        0,
    )
    run = store.get_run(PROJECT, RUN)
    assert run is not None
    for found in (store.case(PROJECT, CASE), *run.cases):
        assert found is not None and found.accepts_clarification == accepts
    return {
        "project": PROJECT,
        "case": CASE,
        "run": RUN,
        "import": IMPORT,
        "legacy_digest": before.result_digest,
    }


def read(table: str, bucket: str, info: dict[str, Any]) -> str:
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.evaluation_import_store import DynamoImportRepository
    from adapters.persistence.evaluation_store import DynamoEvaluationRepository

    artifacts = S3ArtifactStore(bucket)
    store = DynamoEvaluationRepository(table, artifacts)
    project = info["project"]
    case = store.case(project, info["case"])
    assert case is not None and case.question == QUESTION
    assert [c.id for c in store.cases(project)] == [info["case"]]
    assert [c.revision for c in store.case_history(project, info["case"])] == [1]
    run = store.get_run(project, info["run"])
    assert run is not None and [c.id for c in run.cases] == [info["case"]]
    [result] = run.results
    assert result.after is not None and result.change == "changed"
    assert result.before.rows == [["00123"]] and result.after.rows == [["123"]]
    assert result.before.result_digest == result.after.result_digest == info["legacy_digest"]
    progress = store.checkpoint(run, info["case"])
    assert progress.before is not None and progress.before.rows == [["00123"]]
    assert progress.before.result_digest == info["legacy_digest"]
    # Exercise the selected release's writers too: a rollback must keep the original
    # digest's meaning when it resumes or reviews records written by the new release.
    store.save_checkpoint(run, info["case"], progress)
    store.save_result(run, result)
    rewritten = store.get_run(project, info["run"])
    assert (
        rewritten is not None and rewritten.results[0].before.result_digest == info["legacy_digest"]
    )
    assert store.checkpoint(rewritten, info["case"]).before == progress.before
    session = DynamoImportRepository(table, artifacts).get(project, info["import"])
    assert session is not None and session.drafts[0].reference.question == QUESTION
    return "case, inputs and import read; comparison and checkpoint rewritten with legacy digests"
