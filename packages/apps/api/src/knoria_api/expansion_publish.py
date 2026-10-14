"""The review registry uses the same reference, metric, evidence and version publication gates."""

from datetime import UTC, datetime

from fastapi import HTTPException, Request

from application.knowledge import evidence
from application.knowledge.change_review import conflicting_writes
from application.knowledge.change_store import ChangeSet
from application.knowledge.identifier_manifest import empty_snapshot
from application.knowledge.knowledge_store import (
    KnowledgeRepository,
    load_snapshot,
    next_version,
    prepare_snapshot,
    publish_version,
)
from application.projects.repository import ProjectRepository
from core.knowledge.edit import ConceptAdd, EditError, RelationTypeAdd, recorded
from knoria_api.edit_verification import verifying
from knoria_api.knowledge_changes import checked_sources
from knoria_api.knowledge_evidence import service as evidence_service


def publish(
    request: Request,
    projects: ProjectRepository,
    user: str,
    project: str,
    sets: list[ChangeSet],
    knowledge: KnowledgeRepository,
    base_version: int,
) -> list[ChangeSet]:
    active = knowledge.active(project)
    before = (
        load_snapshot(request.app.state.artifacts, active) if active else empty_snapshot(project)
    )
    if before.version != base_version:
        raise HTTPException(409, "확인한 뒤 지식 버전이 바뀌었습니다.")
    source_revision = knowledge.source_revision(project)
    review = evidence_service(request)
    effective = checked_sources(review, sets)
    if conflicting_writes(before, [], groups=[change.changes for change in effective]):
        raise HTTPException(422, "선택한 정의가 같은 대상에 서로 다른 값을 씁니다.")
    after = before
    try:
        for change in effective:
            after = recorded(after, change.changes)
        after = prepare_snapshot(after, before)
        for item in effective:
            for edit in item.changes:
                if isinstance(edit, ConceptAdd | RelationTypeAdd) and not evidence.declares(
                    edit, after
                ):
                    raise EditError(
                        "선택한 정의가 기존 정의와 다릅니다. "
                        "별개의 이름으로 정의하거나 기존 정의를 먼저 정리하세요."
                    )
    except EditError as error:
        raise HTTPException(422, str(error)) from error
    after = verifying(request.app.state.question_runner, project, projects.scope_of(project, user))(
        before, after
    )
    now = datetime.now(UTC)
    after = after.model_copy(
        update={"version": next_version(knowledge, project), "created_at": now}
    )
    ledger = review.ledger(active, before) if active else evidence.carry(None, before)
    version = publish_version(
        request.app.state.artifacts,
        knowledge,
        after,
        origin=",".join(f"change:{change.id}" for change in sets),
        applied="approved",
        replaces=active.version if active else None,
        evidence=evidence.apply(ledger, before, effective, user),
        source_revision=source_revision,
    )
    request.app.state.published(project, version.version)
    return [
        change.model_copy(
            update={
                "status": "applied",
                "applied_version": version.version,
                "decided_by": user,
                "decided_at": now,
            }
        )
        for change in sets
    ]
