"""A reference case accepting an ask-back (accepts_clarification), stored by this tree's
writers as a case, the inputs of a run and an import draft, read by the selected older
release: which refuses a case field it does not know, so must find the case without it."""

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
        EvaluationCheck,
        EvaluationRun,
        ReferenceCase,
    )

    accepts = ["지역", "기간"]
    case = ReferenceCase(
        id=CASE,
        project_id=PROJECT,
        title=QUESTION,
        question=QUESTION,
        checks=[EvaluationCheck(kind="number", minimum=2, maximum=2)],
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
    return {"project": PROJECT, "case": CASE, "run": RUN, "import": IMPORT}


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
    session = DynamoImportRepository(table, artifacts).get(project, info["import"])
    assert session is not None and session.drafts[0].reference.question == QUESTION
    return "case, run inputs and import draft read; the accepted ask-back kept beside them"
