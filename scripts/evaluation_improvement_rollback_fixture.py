"""Real improvement writers, read/erased by the selected older release."""

from datetime import datetime
from typing import Any


def write(table: str, artifacts: Any, at: datetime) -> dict[str, Any]:
    from adapters.persistence.evaluation_improvements import DynamoImprovementRepository
    from adapters.persistence.repository import DynamoProjectRepository
    from application.knowledge.evaluation_diagnostics import split_cases
    from application.knowledge.evaluation_improvement import draft
    from application.knowledge.evaluation_improvement_models import IndependentCandidate
    from application.knowledge.evaluation_improvement_store import ImprovementStore
    from application.knowledge.evaluation_models import (
        EvaluationCheck,
        EvaluationRun,
        ReferenceCase,
    )
    from application.knowledge.expansion_store import ExpansionConflict
    from application.projects.repository import Project
    from core.knowledge.edit import TermAdd
    from core.knowledge.model import KnowledgeSnapshot, TermKnowledge

    projects = DynamoProjectRepository(table)
    store = ImprovementStore(DynamoImprovementRepository(table), artifacts)
    ids = []
    for suffix in ("private", "closed"):
        project = f"project-improvement-{suffix}"
        projects.create(
            Project(
                id=project, name="Private improvement", description="", created_at=at, updated_at=at
            ),
            "owner",
        )
        snapshot = KnowledgeSnapshot(
            project_id=project,
            version=1,
            created_at=at,
            analysis_runs=[],
            tables=[],
            metrics=[],
            concepts=[],
            code_domains=[],
            joins=[],
        )
        cases = [
            ReferenceCase(
                id=name,
                project_id=project,
                title=name,
                question=f"What is {name}?",
                checks=[EvaluationCheck(kind="contains", value="business expectation")],
                created_by="owner",
                updated_at=at,
            )
            for name in ("alpha", "beta")
        ]
        run = EvaluationRun(
            id="evaluation",
            project_id=project,
            status="completed",
            requested_by="owner",
            created_at=at,
            base_version=1,
            model_id="model",
            candidate_model_id="model",
            cases=cases,
            today=at.date(),
        )
        candidate = IndependentCandidate(
            id="definition",
            source_document="guide",
            source_version=1,
            source_digest="source",
            title="Independent definition",
            requester_relative=False,
            changes=[
                TermAdd(
                    term=TermKnowledge(
                        term="Customer",
                        meaning="Account holder",
                        source="document:guide",
                        added_by="owner",
                        added_at=at,
                    )
                )
            ],
        )
        made = draft(store, run, snapshot, 0, candidate, split_cases(run).generation)
        if suffix == "closed":
            projects.close(project)
            try:
                store.put(project, f"PROPOSAL:{made.id}", {"state": "verified"}, 1)
            except ExpansionConflict:
                pass
            else:
                raise AssertionError("late writer revived a deleted project")
        ids.append({"project": project, "proposal": made.id})
    return {"records": ids}


def read(table: str, bucket: str, info: dict[str, Any]) -> str:
    from adapters.persistence.change_store import DynamoChangeRepository
    from adapters.persistence.expansion_store import DynamoExpansionReader
    from adapters.persistence.project_deletion import DynamoRecords, S3Prefixes
    from adapters.persistence.repository import DynamoProjectRepository

    rows = DynamoExpansionReader(table)
    for item in info["records"]:
        project = item["project"]
        key = f"EVAL_IMPROVEMENT:PROPOSAL:{item['proposal']}"
        assert rows.get(project, key) is not None
        assert DynamoChangeRepository(table).pending(project) == []
        DynamoProjectRepository(table).close(project)
        S3Prefixes(bucket).delete_prefix(f"projects/{project}/")
        DynamoRecords(table).erase(project)
        assert rows.get(project, key) is None
        assert not S3Prefixes(bucket).any(f"projects/{project}/")
    return "drafts private; late writes refused; old eraser removes headers and artifacts"
