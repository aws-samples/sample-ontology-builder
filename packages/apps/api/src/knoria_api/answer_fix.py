"""Fixing the knowledge from an answer: the form of the kind the person chose, filled by
Claude from the answer (application/knowledge/answer_fix). Nothing is applied here: the
changes go into the person's draft, reviewed with their impact (knowledge_impact
`focus`) and applied or proposed like every edit."""

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from application.knowledge.answer_fix import FixDraft, Kind, draft_fix
from application.knowledge.knowledge_store import load_snapshot
from application.projects.access import Role, require_whole_data
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import QuestionRepository
from core.languages import Language
from core.query.firewall import EVERYTHING
from knoria_api.auth import CurrentPrincipal
from knoria_api.knowledge import Knowledge
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Artifacts

router = APIRouter(prefix="/projects/{project_id}/questions", tags=["questions"])


class FixInput(BaseModel):
    kind: Kind
    # What the person saw is wrong, in their words (optional): read before the answer.
    note: str = Field(default="", max_length=1000)
    # The screen's language: what the filler says when the note tells none.
    language: Language | None = None
    # That what the form is filled from (FixDraft.read_with) is sent back with what is saved of
    # it (ChangeInput.read_with). A page opened before a release that keeps this does not say
    # so, and Claude's words would be saved for the person's own.
    returns_read: bool = False


@router.post("/{question_id}/fix")
def fix(
    project_id: str,
    question_id: str,
    body: FixInput,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
) -> FixDraft:
    """The form of `kind` filled from the answer to `question_id`, on the active
    knowledge: changes for the person's draft, or none for them to fill (all that a screen
    which does not send back what it was filled from is given: `returns_read`)."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    questions: QuestionRepository = request.app.state.questions
    question = questions.get(project_id, question_id)
    if question is None or question.answer is None:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    version = knowledge.active(project_id)
    if version is None:
        raise HTTPException(409, "아직 적용된 지식이 없습니다.")
    if not body.returns_read:
        return FixDraft(kind=body.kind)
    runner: QuestionRunner = request.app.state.question_runner
    # The answer is of its conversation, and Claude is given the knowledge's words beside it.
    read = runner.conversation_read(
        project_id, question.conversation_id, EVERYTHING, [version.version]
    )
    return draft_fix(
        load_snapshot(artifacts, version),
        question,
        body.kind,
        body.note,
        runner.model_client(),
        runner.model_id,
        now=datetime.now(UTC),
        by=principal.sub,
        language=body.language,
        read=read,
    )
