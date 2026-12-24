"""Editing the knowledge: propose a change set, then apply it as a new version.

An editor may propose and apply in one step; a viewer proposes, and an editor
applies or discards. Several pending sets apply together as one version, so the
knowledge moves in reviewed batches, not a version per word. Applying re-checks the
changes against the active version, so a proposal made against an older version is
applied only if it still fits.

A client that names the version it drafted on (`base_version`), or the impact it was
shown (`impact_token`), is refused with a coded 409 when the knowledge moved under it,
so a draft reviewed on one version never lands silently on another.
"""

import json
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Annotated, Literal, Self

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, StringConstraints, model_validator

from application.artifacts import ArtifactStore
from application.knowledge import evidence
from application.knowledge.change_review import conflicting_writes
from application.knowledge.change_store import (
    ChangeBusy,
    ChangeRepository,
    ChangeSet,
    ReviewRejection,
    new_change_set,
)
from application.knowledge.evidence_review import EvidenceReview, EvidenceUnavailable
from application.knowledge.identifier_manifest import first_snapshot
from application.knowledge.impact_reading import impact_token
from application.knowledge.knowledge_store import (
    KnowledgeRepository,
    load_snapshot,
    next_version,
    prepare_snapshot,
    publish_version,
)
from application.knowledge.views import view_of
from application.projects.access import Role, require, require_whole_data
from application.questions.question_runner import QuestionRunner
from core.analysis.athena import QueryResult
from core.knowledge.edit import Change, EditError, JoinAdd, apply_changes, minted, recorded
from core.knowledge.human_joins import measure
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.wording import as_read
from core.query.firewall import EVERYTHING
from knoria_api.auth import CurrentPrincipal
from knoria_api.edit_verification import Verify, verifying
from knoria_api.errors import coded
from knoria_api.evaluation_review import ApplyReading, EvaluationReceipt, checked_evaluation
from knoria_api.knowledge import Knowledge
from knoria_api.knowledge_evidence import service as evidence_service
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Artifacts

# A member kept to part of the knowledge proposed what does not fit the rest of it: that is
# all they are told of it, never what stands there.
_UNSEEN = "이 제안은 지금 지식과 맞지 않습니다. 프로젝트 소유자나 편집자에게 알려 주세요."


class ChangeInput(EvaluationReceipt):
    title: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = ""
    changes: list[Change] = Field(min_length=1, max_length=100)
    # An editor's own edit, applied right away instead of waiting for review.
    apply: bool = False
    # The active version the draft was made on; refused if the knowledge has moved since.
    base_version: int | None = None
    # The token /knowledge/impact returned for these changes; refused if it no longer fits.
    impact_token: str | None = None
    # What a model that drafted them had read of the documents (FixDraft.read_with); None: the
    # person wrote them.
    read_with: list[Annotated[str, StringConstraints(max_length=300)]] | None = Field(
        default=None, max_length=200
    )

    @model_validator(mode="after")
    def reviewed_apply(self) -> Self:
        if self.apply and (self.base_version is None or not self.impact_token):
            raise ValueError("반영할 변경의 기준 버전과 확인한 영향이 필요합니다.")
        return self


class ChangeList(BaseModel):
    changes: list[ChangeSet]
    # The history's next page: the change id to read on from (`before`); None: no more,
    # or the pending sets (all of them, at once).
    next: str | None = None


def _changes(request: Request) -> ChangeRepository:
    kept: ChangeRepository = request.app.state.knowledge_changes
    return kept


def _published(request: Request) -> Callable[[str, int], None]:
    """What follows a version a change published (app.py: its graph, its other languages)."""
    kept: Callable[[str, int], None] = request.app.state.published
    return kept


Changes = Annotated[ChangeRepository, Depends(_changes)]
log = logging.getLogger(__name__)
router = APIRouter(prefix="/projects/{project_id}/knowledge/changes", tags=["knowledge"])


def _active(
    knowledge: KnowledgeRepository, artifacts: ArtifactStore, project_id: str
) -> KnowledgeSnapshot:
    version = knowledge.active(project_id)
    if version is None:
        return first_snapshot(project_id)
    return load_snapshot(artifacts, version)


def _refuse_moved(
    project_id: str, body: ChangeInput, active_version: int, source_revision: int = 0
) -> None:
    """Refuse a draft made on another version, or applied under an impact that is stale."""
    if body.base_version is not None and body.base_version != active_version:
        raise coded(
            409,
            "knowledge.base_moved",
            f"버전 {body.base_version}에서 시작한 변경인데 지식은 지금 버전 "
            f"{active_version}입니다. 새 지식에서 다시 확인하세요.",
            base_version=body.base_version,
            active_version=active_version,
        )
    if (
        body.apply
        and body.impact_token is not None
        and body.impact_token
        != impact_token(project_id, active_version, body.changes, source_revision=source_revision)
    ):
        raise coded(
            409,
            "knowledge.impact_stale",
            "확인한 영향이 지금 변경이나 지식과 맞지 않습니다. 영향을 다시 확인하세요.",
            active_version=active_version,
        )


def measured_joins(
    request: Request, project_id: str, snapshot: KnowledgeSnapshot, changes: list[Change]
) -> list[Change]:
    """`changes` with each join a person adds measured on the data now, whatever the request
    says it measured (human_joins.measure): one the data does not bear out is refused."""
    if not any(isinstance(c, JoinAdd) for c in changes):
        return changes
    runner: QuestionRunner = request.app.state.question_runner
    run = runner.sql_runner(project_id, snapshot)
    now = datetime.now(UTC)

    def measured(change: Change) -> Change:
        if not isinstance(change, JoinAdd):
            return change

        def query(sql: str) -> QueryResult:
            result: QueryResult = run(change.child_table, sql)
            return result

        return measure(snapshot, change, query, now)

    return [measured(c) for c in changes]


@router.post("/join-measure")
def measure_join(
    project_id: str,
    body: JoinAdd,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
) -> JoinAdd:
    """A join a person names, measured on the data: what it would be kept as, or why it
    is not a join (422, its numbers in the words). Nothing is written."""
    require_whole_data(projects, project_id, principal.sub)
    snapshot = _active(knowledge, artifacts, project_id)
    try:
        [measured] = measured_joins(request, project_id, snapshot, [body])
    except EditError as error:
        raise HTTPException(422, str(error)) from error
    assert isinstance(measured, JoinAdd)
    return measured


def _verify(request: Request, projects: ProjectRepo, project_id: str, user: str) -> Verify:
    """How an apply of this request verifies what it adds or redefines: on the question
    runner's sources, in the person's scope."""
    runner: QuestionRunner = request.app.state.question_runner
    return verifying(runner, project_id, projects.scope_of(project_id, user))


def apply_sets(
    published: Callable[[str, int], None],
    knowledge: KnowledgeRepository,
    artifacts: ArtifactStore,
    sets: list[ChangeSet],
    user: str,
    verify: Verify,
    *,
    evidence_review: EvidenceReview,
    expected_base: int | None = None,
    source_revision: int | None = None,
) -> list[ChangeSet]:
    """Apply `sets` in order as one new version, followed by `published` (its graph loaded,
    its words in the project's other languages started);
    each is marked applied in it. What they add or redefine is verified first
    (edit_verification): refused, nothing is applied. The version says which documents gave it
    the words they write (`evidence_review`): one that did not would show them to a member who
    was granted none of those."""
    originals = sets
    revision = knowledge.source_revision(sets[0].project_id)
    if source_revision is not None and revision != source_revision:
        raise coded(409, "knowledge.evidence_moved", "원문이 바뀌었습니다. 다시 검토하세요.")
    sets = checked_sources(evidence_review, sets)
    snapshot = _active(knowledge, artifacts, sets[0].project_id)
    if expected_base is not None and snapshot.version != expected_base:
        raise coded(409, "knowledge.base_moved", "검토한 뒤 지식이 바뀌었습니다. 다시 확인하세요.")
    conflicts = conflicting_writes(snapshot, [], groups=[s.changes for s in sets])
    if conflicts:
        raise coded(
            409,
            "knowledge.review_conflict",
            "같은 지식에 서로 다른 값을 쓰는 변경이 있습니다. 하나의 기준으로 정리하세요.",
            conflicts=[c.model_dump() for c in conflicts],
        )
    edited = snapshot
    for change in sets:
        try:
            edited = recorded(edited, change.changes)
        except EditError as error:
            raise HTTPException(422, f"{change.title}: {error}") from error
    edited = verify(snapshot, prepare_snapshot(edited, snapshot))
    now = datetime.now(UTC)
    edited = edited.model_copy(
        update={"version": next_version(knowledge, snapshot.project_id), "created_at": now}
    )
    basis = knowledge.get(snapshot.project_id, snapshot.version)
    version = publish_version(
        artifacts,
        knowledge,
        edited,
        origin=",".join(f"change:{c.id}" for c in sets),
        applied="approved",
        replaces=snapshot.version if basis is not None else None,
        evidence=evidence.apply(
            evidence_review.kept(basis, snapshot)
            if basis is not None
            else evidence.carry(None, snapshot),
            snapshot,
            sets,
            user,
            lambda: evidence_review.waiting(snapshot.project_id),
        ),
        source_revision=revision,
    )
    if version.version != snapshot.version:
        published(edited.project_id, version.version)
    return [
        change.model_copy(
            update={
                "status": "applied",
                "applied_version": version.version,
                "decided_by": user,
                "decided_at": now,
            }
        )
        for change in originals
    ]


def checked_sources(review: EvidenceReview, sets: list[ChangeSet]) -> list[ChangeSet]:
    try:
        return review.validate(sets)
    except EvidenceUnavailable as error:
        raise coded(
            422,
            "knowledge.evidence_unavailable",
            str(error),
            change_id=error.change,
            change_index=error.index,
            evidence_incomplete=error.incomplete,
            sources=[s.model_dump() for s in error.sources],
        ) from error


@router.get("")
def list_changes(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    changes: Changes,
    status: Literal["pending"] | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: str | None = None,
) -> ChangeList:
    """The sets waiting for review (`status=pending`), all of them, read by their own
    entry; or the history, newest first, a page of `limit` at a time (`before`: the
    `next` of the page before)."""
    require_whole_data(projects, project_id, principal.sub)
    if status == "pending":
        return ChangeList(changes=changes.pending(project_id))
    page, following = changes.history(project_id, limit, before)
    return ChangeList(changes=page, next=following)


@router.post("", status_code=201)
def propose(
    project_id: str,
    body: ChangeInput,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
    changes: Changes,
) -> ChangeSet:
    _, role = require(projects, project_id, principal.sub, Role.VIEWER)
    if any(isinstance(change, JoinAdd) for change in body.changes):
        # A join is measured on its tables whole (measured_joins), its counts and columns
        # said back: as /join-measure, only one who reads all of the data may name one.
        require_whole_data(projects, project_id, principal.sub)
    if body.apply and not role.allows(Role.EDITOR):
        raise HTTPException(
            403, "지식을 바로 적용하려면 편집 권한이 필요합니다. 제안으로 보내세요."
        )
    snapshot = _active(knowledge, artifacts, project_id)
    source_revision = knowledge.source_revision(project_id)
    _refuse_moved(project_id, body, snapshot.version, source_revision)
    # An evaluation's impact was measured for the request as asked (its words).
    asked = body.changes
    scope, now = projects.scope_of(project_id, principal.sub), datetime.now(UTC)
    try:
        measured = measured_joins(request, project_id, snapshot, asked)
    except EditError as error:
        raise HTTPException(422, str(error)) from error

    def fits(known: KnowledgeSnapshot, refused: str = "") -> tuple[list[Change], KnowledgeSnapshot]:
        # A meaning linked: its id minted here, its decider the person asking.
        try:
            changes = minted(known, measured, by=principal.sub, at=now)
            return changes, apply_changes(known, changes)
        except EditError as error:
            raise HTTPException(422, refused or str(error)) from error

    if scope != EVERYTHING:
        # Read against the knowledge as they see it first: why it does not fit that is theirs
        # to know, and what is kept from them is as if it were not there.
        fits(view_of(artifacts, snapshot, scope))
    made, proposed = fits(snapshot, "" if scope == EVERYTHING else _UNSEEN)
    body = body.model_copy(update={"changes": made})
    prepare_snapshot(proposed, snapshot)  # checked now, so a proposal can apply
    try:
        change = new_change_set(
            project_id,
            body.changes,
            title=body.title or f"변경 {len(body.changes)}개",
            author=principal.sub,
            base_version=snapshot.version,
        )
    except EditError as error:  # a kind not written yet (reader first)
        raise HTTPException(422, str(error)) from error
    if body.read_with is not None:
        change = change.model_copy(update={"read_with": as_read(body.read_with)})
    if body.apply:
        checked_evaluation(
            request,
            project_id,
            impact_token(project_id, snapshot.version, asked, source_revision=source_revision),
            body,
        )
        [change] = apply_sets(
            _published(request),
            knowledge,
            artifacts,
            [change],
            principal.sub,
            _verify(request, projects, project_id, principal.sub),
            expected_base=snapshot.version,
            evidence_review=evidence_service(request),
            source_revision=source_revision,
        )
    changes.put(change)
    return change


def applied_in(knowledge: KnowledgeRepository, project_id: str) -> dict[str, int]:
    """Only the active lineage proves a change was activated.

    A claimed version can survive an ambiguous failed activation. Its record and
    default published status alone are not a publication receipt.
    """
    found: dict[str, int] = {}
    version = knowledge.active(project_id)
    visited: set[int] = set()
    while version is not None and version.version not in visited:
        visited.add(version.version)
        for part in version.origin.split(","):
            if part.startswith("change:") and version.status != "discarded":
                found.setdefault(part.removeprefix("change:"), version.version)
        version = (
            knowledge.get(project_id, version.base_version)
            if version.base_version is not None
            else None
        )
    return found


def reject_rolled_back(
    knowledge: KnowledgeRepository, project: str, ids: list[str], current: dict[str, int]
) -> None:
    """A retry can recover an active apply, but cannot reverse a later rollback."""
    missing = set(ids) - current.keys()
    if not missing:
        return
    activated = knowledge.activated_versions(project)
    versions = knowledge.list(project)
    # Older releases recorded successful promotions after activation. Keep these
    # proofs too, without treating a claimed published record as an activation.
    for version in versions:
        for decision in version.decisions:
            if decision.action == "promote":
                activated.add(version.version)
                if decision.replaced is not None:
                    activated.add(decision.replaced)
    for version in versions:
        if version.version in activated and any(
            part.removeprefix("change:") in missing
            for part in version.origin.split(",")
            if part.startswith("change:")
        ):
            raise HTTPException(
                409,
                "이 변경은 이전에 적용된 뒤 롤백되었습니다. 다시 적용하려면 새 변경을 검토하세요.",
            )


def applied_once(
    published: Callable[[str, int], None],
    knowledge: KnowledgeRepository,
    artifacts: ArtifactStore,
    sets: list[ChangeSet],
    user: str,
    verify: Verify,
    *,
    evidence_review: EvidenceReview,
    expected_base: int | None = None,
    source_revision: int | None = None,
) -> list[ChangeSet]:
    """apply_sets, but a change a version already applied (a decision whose claim ran out
    while it published, then decided again) is not applied twice: it is written applied
    with the version that applied it."""
    before = applied_in(knowledge, sets[0].project_id)
    reject_rolled_back(knowledge, sets[0].project_id, [c.id for c in sets], before)
    now = datetime.now(UTC)
    done = [
        c.model_copy(
            update={
                "status": "applied",
                "applied_version": before[c.id],
                "decided_by": user,
                "decided_at": now,
            }
        )
        for c in sets
        if c.id in before
    ]
    rest = [c for c in sets if c.id not in before]
    applied = (
        apply_sets(
            published,
            knowledge,
            artifacts,
            rest,
            user,
            verify,
            evidence_review=evidence_review,
            expected_base=expected_base,
            source_revision=source_revision,
        )
        if rest
        else []
    )
    return [*done, *applied]


def written(changes: ChangeRepository, change: ChangeSet, claimed: str) -> None:
    """The decision written while its claim holds. An apply refused after it published
    (its claim ran out and was taken) is written still: what it applied is in the
    knowledge, and its record says so (a decision after it finds the change applied,
    applied_once). Any other decision refused so is refused: it acted on nothing."""
    try:
        changes.put(change, claimed)
    except ChangeBusy as busy:
        if change.status != "applied":
            raise coded(409, ChangeBusy.code, "다른 요청이 이 변경을 이미 처리했습니다.") from busy
        log.warning("change.decision_lost %s", json.dumps({"change": change.id}))
        changes.put(change)


@contextmanager
def decided(changes: ChangeRepository, sets: list[ChangeSet]) -> Iterator[dict[str, str]]:
    """Each change held for this request to decide (change_store.claim), so that a
    decision made at the same moment is refused, not made twice; the claims of what was
    not written let go if the decision failed. Yields change id -> its claim."""
    claims: dict[str, str] = {}
    try:
        for change in sets:
            claims[change.id] = changes.claim(change.project_id, change.id)
    except ChangeBusy as busy:
        for change_id, token in claims.items():
            changes.release(sets[0].project_id, change_id, token)
        raise coded(
            409, ChangeBusy.code, "다른 요청이 이 변경을 처리하고 있거나 이미 처리했습니다."
        ) from busy
    try:
        yield claims
    finally:
        for change_id, token in claims.items():  # the ones not written
            changes.release(sets[0].project_id, change_id, token)


def pending_set(changes: ChangeRepository, project_id: str, change_id: str) -> ChangeSet:
    change = changes.get(project_id, change_id)
    if change is None:
        raise HTTPException(404, "변경을 찾을 수 없습니다.")
    if change.status != "pending":
        raise HTTPException(409, "이미 처리된 변경입니다.")
    return change


@router.post("/{change_id}/apply")
def apply(
    project_id: str,
    change_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
    changes: Changes,
    review: ApplyReading,
) -> ChangeSet:
    require(projects, project_id, principal.sub, Role.EDITOR)
    pending = pending_set(changes, project_id, change_id)
    if pending.origin.startswith(("document:", "collection:")):
        require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    with decided(changes, [pending]) as claims:
        current = _active(knowledge, artifacts, project_id)
        source_revision = knowledge.source_revision(project_id)
        expected = impact_token(
            project_id,
            current.version,
            pending.changes,
            [pending.id],
            source_revision=source_revision,
        )
        if review.base_version != current.version or review.impact_token != expected:
            raise coded(
                409, "knowledge.impact_stale", "검토한 변경 내용이나 지식 버전이 바뀌었습니다."
            )
        checked_evaluation(request, project_id, expected, review)
        [change] = applied_once(
            _published(request),
            knowledge,
            artifacts,
            [pending],
            principal.sub,
            _verify(request, projects, project_id, principal.sub),
            expected_base=review.base_version,
            evidence_review=evidence_service(request),
            source_revision=source_revision,
        )
        written(changes, change, claims[change.id])
        claims.pop(change.id)
    return change


class ApplyInput(ApplyReading):
    ids: list[str] = Field(min_length=1, max_length=100)


@router.post("/apply")
def apply_together(
    project_id: str,
    body: ApplyInput,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
    changes: Changes,
) -> ChangeList:
    """Apply several pending change sets as one version, oldest first."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    pending = sorted(
        (pending_set(changes, project_id, i) for i in dict.fromkeys(body.ids)),
        key=lambda c: (c.created_at, c.id),
    )
    if any(s.origin.startswith(("document:", "collection:")) for s in pending):
        require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    with decided(changes, pending) as claims:
        # Bind the reviewed batch to both the base and the actual pending contents.
        current = _active(knowledge, artifacts, project_id)
        if body.base_version != current.version:
            raise coded(
                409,
                "knowledge.base_moved",
                "검토한 뒤 지식이 바뀌었습니다. 현재 지식에서 다시 확인하세요.",
            )
        source_revision = knowledge.source_revision(project_id)
        expected = impact_token(
            project_id,
            current.version,
            [c for s in pending for c in s.changes],
            body.ids,
            source_revision=source_revision,
        )
        if body.impact_token != expected:
            raise coded(
                409,
                "knowledge.impact_stale",
                "검토한 변경 내용이 달라졌습니다. 영향을 다시 확인하세요.",
            )
        checked_evaluation(request, project_id, expected, body)
        applied = applied_once(
            _published(request),
            knowledge,
            artifacts,
            pending,
            principal.sub,
            _verify(request, projects, project_id, principal.sub),
            expected_base=body.base_version,
            evidence_review=evidence_service(request),
            source_revision=source_revision,
        )
        for change in applied:
            written(changes, change, claims[change.id])
            claims.pop(change.id)
    return ChangeList(changes=applied)


class DiscardInput(BaseModel):
    remember: bool = False
    reason: str = Field(default="", max_length=1000)


@router.post("/{change_id}/discard")
def discard(
    project_id: str,
    change_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    changes: Changes,
    knowledge: Knowledge,
    artifacts: Artifacts,
    body: DiscardInput | None = None,
) -> ChangeSet:
    _, role = require(projects, project_id, principal.sub, Role.VIEWER)
    change = pending_set(changes, project_id, change_id)
    if change.author != principal.sub and not role.allows(Role.EDITOR):
        raise HTTPException(403, "다른 사람의 제안은 편집 권한이 있어야 취소할 수 있습니다.")
    discarded = change.model_copy(
        update={"status": "discarded", "decided_by": principal.sub, "decided_at": datetime.now(UTC)}
    )
    if body and body.remember:
        from application.documents.proposal_review import review_key, scope_of

        require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
        if (
            not change.review_key
            or not change.review_sources
            or change.review_scope != scope_of(change.origin)
            or not body.reason.strip()
        ):
            raise HTTPException(
                422,
                "기억할 검토 단위와 제외 이유가 필요합니다. 이전 제안은 새로 분석한 뒤 설정하세요.",
            )
        source_revision = knowledge.source_revision(project_id)
        active = knowledge.active(project_id)
        snapshot = load_snapshot(artifacts, active) if active else None
        checked_sources(evidence_service(request), [change])
        current = review_key(
            project_id,
            change.review_scope,
            change.changes,
            change.review_sources,
            snapshot,
        )
        if current != change.review_key:
            raise coded(
                409,
                "knowledge.review_moved",
                "기존 정의가 바뀌었습니다. 새 제안에서 다시 검토하세요.",
            )
        discarded = discarded.model_copy(
            update={
                "rejection": ReviewRejection(
                    project_id=project_id,
                    scope=change.review_scope,
                    key=current,
                    change_id=change.id,
                    title=change.title,
                    reason=body.reason.strip(),
                    by=principal.sub,
                    at=datetime.now(UTC),
                    knowledge_version=active.version if active else 0,
                    source_revision=source_revision,
                )
            }
        )
    with decided(changes, [change]) as claims:
        written(changes, discarded, claims[change.id])
        claims.pop(change.id)
    return discarded


class RejectionList(BaseModel):
    items: list[ReviewRejection]
    next: str | None = None


@router.get("/remembered")
def remembered(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    changes: Changes,
    after: str = Query("", max_length=220),
    limit: int = Query(50, ge=1, le=100),
) -> RejectionList:
    require_whole_data(projects, project_id, principal.sub, Role.VIEWER)
    items, next_key = changes.rejections(project_id, limit, after)
    return RejectionList(items=items, next=next_key)


class ReopenRejection(BaseModel):
    scope: str = Field(min_length=1, max_length=200)
    key: str = Field(pattern=r"^[0-9a-f]{64}$")
    change_id: str = Field(min_length=1, max_length=150)


@router.post("/remembered/reopen")
def reopen_rejection(
    project_id: str,
    body: ReopenRejection,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    changes: Changes,
) -> dict[str, bool]:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    try:
        changes.forget_rejection(project_id, body.scope, body.key, body.change_id)
    except ChangeBusy as error:
        raise coded(
            409, "knowledge.review_moved", "제외 기억이 바뀌었습니다. 다시 확인하세요."
        ) from error
    return {"forgotten": True}
