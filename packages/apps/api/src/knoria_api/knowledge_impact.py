"""What a change would do, shown before anyone applies it.

The candidate knowledge is the active version with the change applied, as applying would
make it. Its reach is every record it adds, removes or changes and what rests on them;
its effect on answers is the questions people asked, compiled again on it. Where a
question's SQL differs, both are run (a few, in parallel, within the request's time) and
their results compared, so a reviewer sees "12 read, 2 answer differently" with the
numbers, and a confirmed question that would change is called out before it does.
"""

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from application.knowledge.change_review import ReviewConflict, conflicting_writes
from application.knowledge.change_store import ChangeRepository
from application.knowledge.identifier_manifest import first_snapshot
from application.knowledge.knowledge_store import load_snapshot, prepare_snapshot
from application.projects.access import require_whole_data
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import QuestionRepository
from core.analysis.athena import QueryResult
from core.knowledge.edit import Change, EditError, apply_changes
from core.knowledge.impact import Asked, Reached, Reread, effects, reached, reread
from core.knowledge.model import KnowledgeSnapshot
from core.query.evaluate import same_result
from core.query.row_policy import certified_sql
from knoria_api.auth import CurrentPrincipal
from knoria_api.errors import coded
from knoria_api.knowledge import Knowledge
from knoria_api.knowledge_changes import checked_sources, impact_token, pending_set
from knoria_api.knowledge_evidence import service as evidence_service
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Artifacts

log = logging.getLogger(__name__)

router = APIRouter(prefix="/projects/{project_id}/knowledge/impact", tags=["knowledge"])

QUESTIONS = 300  # the newest asked, read again
COMPARED = 6  # differing questions whose results are run and compared
BUDGET_S = 20.0  # within the API's time
SHOWN_ROWS = 5
SHOWN_REACH = 80


class ImpactInput(BaseModel):
    changes: list[Change] = Field(default=[], max_length=100)
    # Waiting change sets applied with them, as they are.
    applies: list[str] = Field(default=[], max_length=100)
    # Compare the results of questions whose SQL differs; off, only SQL is compared.
    run: bool = True


class Compared(BaseModel):
    columns: list[str] = []
    before: list[list[str | None]] = []
    after: list[list[str | None]] = []
    same: bool | None = None
    error: str = ""


class RereadResult(Reread):
    compared: Compared | None = None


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
    # No confirmed question breaks or answers differently.
    safe: bool
    # Sent back with the changes when applying them: refused if the knowledge or the
    # changes are no longer the ones this impact was read for.
    impact_token: str
    confirmed_read: int = 0
    results_compared: int = 0
    results_unchecked: int = 0
    conflicts: list[ReviewConflict] = []


def _changes(request: Request) -> ChangeRepository:
    kept: ChangeRepository = request.app.state.knowledge_changes
    return kept


def _questions(request: Request) -> QuestionRepository:
    kept: QuestionRepository = request.app.state.questions
    return kept


def _runner(request: Request) -> QuestionRunner:
    kept: QuestionRunner = request.app.state.question_runner
    return kept


Changes = Annotated[ChangeRepository, Depends(_changes)]
Questions = Annotated[QuestionRepository, Depends(_questions)]
Runner = Annotated[QuestionRunner, Depends(_runner)]


def _asked(questions: QuestionRepository, project_id: str) -> list[Asked]:
    """The newest question of each wording that was answered with a QuerySpec."""
    found: dict[str, Asked] = {}
    for q in questions.list(project_id, QUESTIONS):
        spec = q.answer.spec if q.answer else None
        if spec is None or q.answer is None or q.answer.status != "answered":
            continue
        key = " ".join(q.question.split())
        if key in found:
            found[key].confirmed = found[key].confirmed or bool(q.verified_id)
            continue
        # Remembering an assumption teaches a word; only verifying confirms the answer.
        found[key] = Asked(q.id, q.question, spec, confirmed=bool(q.verified_id))
    return list(found.values())


def _compare(
    run_before: Callable[..., QueryResult],
    run_after: Callable[..., QueryResult],
    reading: Reread,
    before_snapshot: KnowledgeSnapshot,
    after_snapshot: KnowledgeSnapshot,
) -> Compared:
    try:
        before_table = reading.before_table or reading.table
        after_table = reading.after_table or reading.table
        before = run_before(
            before_table, certified_sql(before_snapshot, reading.before_sql, before_table)
        )
        after = run_after(
            after_table, certified_sql(after_snapshot, reading.after_sql, after_table)
        )
    except Exception as error:
        log.exception("_compare failed")
        return Compared(error=f"{type(error).__name__}: {error}"[:300])
    return Compared(
        columns=after.columns,
        before=[list(r) for r in before.rows[:SHOWN_ROWS]],
        after=[list(r) for r in after.rows[:SHOWN_ROWS]],
        same=same_result(before, QueryResult(after.columns, after.rows, 0)),
    )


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
    questions: Questions,
    runner: Runner,
) -> Impact:
    require_whole_data(projects, project_id, principal.sub)
    source_revision = knowledge.source_revision(project_id)
    version = knowledge.active(project_id)
    before = (
        load_snapshot(artifacts, version) if version is not None else first_snapshot(project_id)
    )
    waiting = sorted(
        (pending_set(changes, project_id, i) for i in dict.fromkeys(body.applies)),
        key=lambda c: (c.created_at, c.id),
    )
    checked_sources(evidence_service(request), waiting)
    together = [c for s in waiting for c in s.changes]
    conflicts = conflicting_writes(before, [], groups=[*[s.changes for s in waiting], body.changes])
    try:
        after = apply_changes(before, [*together, *body.changes])
    except EditError as error:
        raise HTTPException(422, str(error)) from error
    after = prepare_snapshot(after, before)

    found = reached(before, after)
    asked = _asked(questions, project_id)
    readings = reread(before, after, asked)
    counts = {
        how: sum(r.how == how for r in readings) for how in ("same", "changes", "breaks", "mends")
    }
    differing = [RereadResult(**r.model_dump()) for r in readings if r.how != "same"]

    if body.run:
        to_run = [r for r in differing if r.how == "changes"][:COMPARED]
        run_before = runner.sql_runner(project_id, before)
        run_after = runner.sql_runner(project_id, after)
        pool = ThreadPoolExecutor(max_workers=COMPARED)
        futures = {
            pool.submit(_compare, run_before, run_after, r, before, after): r for r in to_run
        }
        done, _ = wait(futures, timeout=BUDGET_S)
        for future, r in futures.items():
            r.compared = (
                future.result() if future in done else Compared(error="시간 안에 세지 못했습니다.")
            )
        pool.shutdown(wait=False, cancel_futures=True)

    confirmed = sum(q.confirmed for q in asked)
    safe = (
        not conflicts
        and confirmed > 0
        and not any(
            r.confirmed
            and (
                r.how == "breaks"
                or (r.how == "changes" and (r.compared is None or r.compared.same is not True))
            )
            for r in differing
        )
    )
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
        safe=safe,
        impact_token=impact_token(
            project_id,
            before.version,
            [*together, *body.changes],
            body.applies,
            source_revision=source_revision,
        ),
        confirmed_read=confirmed,
        conflicts=conflicts,
        results_compared=sum(
            r.compared is not None and r.compared.same is not None for r in differing
        ),
        results_unchecked=sum(
            r.how == "changes" and (r.compared is None or r.compared.same is None)
            for r in differing
        ),
    )
