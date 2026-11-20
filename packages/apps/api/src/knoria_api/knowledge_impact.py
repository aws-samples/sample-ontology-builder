"""What a change would do, shown before anyone applies it.

The candidate knowledge is the active version with the change applied, as applying would
make it. Its reach is every record it adds, removes or changes and what rests on them;
its effect on answers is the questions people asked, compiled again on it. Where a
question's SQL differs, both are run (a few, in parallel, within the request's time) and
their results compared, so a reviewer sees "12 read, 2 answer differently" with the
numbers, and a confirmed question that would change is called out before it does.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from application.knowledge.change_review import ReviewConflict, conflicting_writes
from application.knowledge.change_store import ChangeRepository
from application.knowledge.identifier_manifest import first_snapshot
from application.knowledge.impact_reading import (
    RereadResult,
    asked_questions,
    compare_results,
    held_regressions,
    impact_token,
    referenced_questions,
    result_groups,
    to_compare,
)
from application.knowledge.knowledge_store import load_snapshot, prepare_snapshot
from application.projects.access import require_whole_data
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import QuestionRepository
from core.knowledge.edit import Change, EditError, apply_changes
from core.knowledge.impact import Asked, Reached, effects, reached, reread
from knoria_api.auth import CurrentPrincipal
from knoria_api.errors import coded
from knoria_api.knowledge import Knowledge, candidate_version
from knoria_api.knowledge_changes import checked_sources, pending_set
from knoria_api.knowledge_evidence import service as evidence_service
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Artifacts

log = logging.getLogger(__name__)

router = APIRouter(prefix="/projects/{project_id}/knowledge/impact", tags=["knowledge"])

SHOWN_REACH = 80


class ImpactInput(BaseModel):
    changes: list[Change] = Field(default=[], max_length=100)
    # Waiting change sets applied with them, as they are.
    applies: list[str] = Field(default=[], max_length=100)
    # Compare the results of questions whose SQL differs; off, only SQL is compared.
    run: bool = True
    # A candidate version applied as it is, instead of changes: read against the active
    # version as promoting it would make it (knowledge.promote_candidate).
    candidate: int | None = Field(default=None, ge=1)
    # A question the changes are made from (answer_fix): read again first, its results
    # compared first, and its reading returned apart (Impact.focus) even when unchanged.
    focus: str = Field(default="", max_length=240)


class Impact(BaseModel):
    base_version: int
    reached: list[Reached]
    reached_total: int
    # Of every reached record (not only those shown): how many break answers, may change
    # them, or change only words (impact.Effect).
    effects: dict[str, int] = {}
    questions_read: int
    counts: dict[str, int]
    # Questions whose reading differs, most serious first; confirmed ones before others.
    differing: list[RereadResult]
    # No confirmed question, nor one a reference case keeps, breaks or answers differently.
    safe: bool
    # Sent back with the changes when applying them: refused if the knowledge or the
    # changes are no longer the ones this impact was read for.
    impact_token: str
    confirmed_read: int = 0
    # The differing questions by their results (result_groups): same, differs,
    # unchecked, breaks.
    results: dict[str, int] = {}
    results_compared: int = 0
    results_unchecked: int = 0
    conflicts: list[ReviewConflict] = []
    # The question the changes are made from, read again (ImpactInput.focus).
    focus: RereadResult | None = None


def _changes(request: Request) -> ChangeRepository:
    kept: ChangeRepository = request.app.state.knowledge_changes
    return kept


def _runner(request: Request) -> QuestionRunner:
    kept: QuestionRunner = request.app.state.question_runner
    return kept


Changes = Annotated[ChangeRepository, Depends(_changes)]
Runner = Annotated[QuestionRunner, Depends(_runner)]


def _referenced(request: Request, project_id: str) -> frozenset[str]:
    """The questions kept reference cases were saved from (their origin_question)."""
    store = getattr(request.app.state, "evaluations", None)
    return referenced_questions(store.cases(project_id)) if store is not None else frozenset()


def focused(request: Request, project_id: str, question_id: str, asked: list[Asked]) -> list[Asked]:
    """`asked` with the question `question_id` first, read as its own wording (one asked
    again in other words is the same question here)."""
    questions: QuestionRepository = request.app.state.questions
    found = questions.get(project_id, question_id)
    answer = found.answer if found else None
    if found is None or answer is None or answer.spec is None or answer.status != "answered":
        return asked
    key = " ".join(found.question.split())
    rest = [a for a in asked if " ".join(a.question.split()) != key]
    held = next((a for a in asked if " ".join(a.question.split()) == key), None)
    first = Asked(
        found.id,
        found.question,
        answer.spec,
        confirmed=bool(found.verified_id) or bool(held and held.confirmed),
        referenced=bool(held and held.referenced),
    )
    return [first, *rest]


def asked_of(request: Request, project_id: str) -> list[Asked]:
    """The questions the impact review reads again, held ones marked."""
    questions: QuestionRepository = request.app.state.questions
    return asked_questions(questions, project_id, _referenced(request, project_id))


@router.post("")
def impact(
    project_id: str,
    body: ImpactInput,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
    changes: Changes,
    runner: Runner,
) -> Impact:
    require_whole_data(projects, project_id, principal.sub)
    source_revision = knowledge.source_revision(project_id)
    version = knowledge.active(project_id)
    before = (
        load_snapshot(artifacts, version) if version is not None else first_snapshot(project_id)
    )
    if body.candidate is not None:
        if body.changes or body.applies:
            raise HTTPException(422, "후보 버전은 다른 변경과 함께 검토하지 않습니다.")
        after = load_snapshot(artifacts, candidate_version(knowledge, project_id, body.candidate))
        together: list[Change] = []
        conflicts: list[ReviewConflict] = []
    else:
        waiting = sorted(
            (pending_set(changes, project_id, i) for i in dict.fromkeys(body.applies)),
            key=lambda c: (c.created_at, c.id),
        )
        checked_sources(evidence_service(request), waiting)
        together = [c for s in waiting for c in s.changes]
        conflicts = conflicting_writes(
            before, [], groups=[*[s.changes for s in waiting], body.changes]
        )
        try:
            after = apply_changes(before, [*together, *body.changes])
        except EditError as error:
            raise HTTPException(422, str(error)) from error
        after = prepare_snapshot(after, before)

    # The reach of the changes alone: the active version prepared as `after` was, so
    # what preparing derives anew (concept and relation forms a release fills) is no
    # change of theirs.
    found = reached(prepare_snapshot(before, before), after)
    asked = asked_of(request, project_id)
    if body.focus:
        asked = focused(request, project_id, body.focus, asked)
    readings = reread(before, after, asked)
    counts = {
        how: sum(r.how == how for r in readings) for how in ("same", "changes", "breaks", "mends")
    }
    differing = [RereadResult(**r.model_dump()) for r in readings if r.how != "same"]
    if body.run:
        compare_results(
            to_compare(differing, first=body.focus),
            runner.sql_runner(project_id, before),
            runner.sql_runner(project_id, after),
            before,
            after,
        )

    # A question a reference case keeps is held as a confirmed one is: its expected
    # result is written down (verified_reference).
    confirmed = sum(q.confirmed or q.referenced for q in asked)
    safe = not conflicts and confirmed > 0 and not held_regressions(differing)
    if knowledge.source_revision(project_id) != source_revision:
        raise coded(409, "knowledge.evidence_moved", "원문이 바뀌었습니다. 다시 검토하세요.")
    return Impact(
        base_version=before.version,
        reached=found[:SHOWN_REACH],
        reached_total=len(found),
        effects=effects(found),
        questions_read=len(readings),
        counts=counts,
        differing=differing[:40],
        focus=next(
            (
                next((d for d in differing if d.question_id == r.question_id), None)
                or RereadResult(**r.model_dump())
                for r in readings
                if body.focus and r.question_id == body.focus
            ),
            None,
        ),
        safe=safe,
        impact_token=impact_token(
            project_id,
            before.version,
            [*together, *body.changes],
            body.applies,
            source_revision=source_revision,
            candidate=body.candidate,
        ),
        confirmed_read=confirmed,
        conflicts=conflicts,
        results=result_groups(differing),
        results_compared=sum(
            r.compared is not None and r.compared.same is not None for r in differing
        ),
        results_unchecked=sum(
            r.how == "changes" and (r.compared is None or r.compared.same is None)
            for r in differing
        ),
    )
