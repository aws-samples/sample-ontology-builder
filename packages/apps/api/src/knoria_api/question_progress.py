"""Progress replay for UI/MCP clients; never used to start an answer."""

from fastapi import APIRouter
from pydantic import BaseModel

from application.questions.question_store import QuestionProgress, QuestionStatus
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.questions import Questions, Runner, get_question

router = APIRouter(prefix="/projects/{project_id}", tags=["questions"])


class ProgressResult(BaseModel):
    question_id: str
    status: QuestionStatus
    events: list[QuestionProgress]
    # First retained sequence; 0 has no history, >1 means earlier events expired.
    first_sequence: int
    withheld: str = ""


@router.get("/questions/{question_id}/progress")
def get_progress(
    project_id: str,
    question_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    runner: Runner,
) -> ProgressResult:
    seen = get_question(project_id, question_id, principal, projects, questions, runner)
    events = [] if seen.withheld else seen.progress
    return ProgressResult(
        question_id=question_id,
        status=seen.status,
        events=events,
        first_sequence=events[0].sequence if events else 0,
        withheld=seen.withheld,
    )
