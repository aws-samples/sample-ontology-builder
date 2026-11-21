"""The gap queue (application/questions/gap_queue): built on asking, read, a group set
aside with a reason; and the one signal a reader gives by hand, that an answer did not
help."""

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from application.projects.access import Role, require, require_whole_data
from application.questions.gap_queue import READ, GapQueue, build, set_aside, stored
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import Question, QuestionRepository, update
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Artifacts

router = APIRouter(prefix="/projects/{project_id}", tags=["gaps"])


@router.get("/gaps")
def read_queue(
    project_id: str, principal: CurrentPrincipal, projects: ProjectRepo, artifacts: Artifacts
) -> GapQueue | None:
    """The queue as last built; None before it is."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    return stored(artifacts, project_id)


@router.post("/gaps/build")
def build_queue(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    artifacts: Artifacts,
) -> GapQueue:
    """The queue of the last two weeks' questions, built now: the signalled questions
    embedded (Nova) and grouped, the largest groups said by Claude."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    questions: QuestionRepository = request.app.state.questions
    runner: QuestionRunner = request.app.state.question_runner
    return build(
        questions.list(project_id, READ),
        project_id,
        artifacts,
        request.app.state.question_embeddings,
        runner.model_client(),
        runner.model_id,
        datetime.now(UTC),
    )


class Reason(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


@router.post("/gaps/{key}/set-aside")
def set_gap_aside(
    project_id: str,
    key: str,
    body: Reason,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    artifacts: Artifacts,
) -> GapQueue:
    """A group set aside with why: it comes back folded with the reason when asked again."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    try:
        return set_aside(
            artifacts, project_id, key, body.reason.strip(), principal.sub, datetime.now(UTC)
        )
    except LookupError as error:
        raise HTTPException(404, "빈틈 묶음을 찾을 수 없습니다.") from error


class Feedback(BaseModel):
    helpful: bool
    reason: str = Field(default="", max_length=500)


@router.post("/questions/{question_id}/feedback")
def feedback(
    project_id: str,
    question_id: str,
    body: Feedback,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, bool]:
    """A reader says an answer did not help (or takes it back): a signal of the gap
    queue, nothing more; it changes no answer and no knowledge."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    questions: QuestionRepository = request.app.state.questions
    found = questions.get(project_id, question_id)
    # Only the one who asked says whether its answer helped, as only they read it again
    # (questions.get_question): another's question is none to them.
    if found is None or found.asked_by != principal.sub:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")

    def marked(q: Question) -> Question:
        return q.model_copy(
            update={
                "feedback": None if body.helpful else "down",
                "feedback_reason": "" if body.helpful else body.reason.strip(),
            }
        )

    update(questions, project_id, question_id, marked)
    return {"helpful": body.helpful}
