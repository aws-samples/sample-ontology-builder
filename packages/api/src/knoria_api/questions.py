"""Questions: asked through the API, answered in the worker.

A question takes a model call and an Athena query, often longer than an HTTP request
may last, so POST records it and starts the worker; the client polls GET.
Each question is answered against the knowledge version active when it runs.
"""

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Protocol
from zoneinfo import ZoneInfo

import boto3
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StringConstraints

from knoria_api.access import Role, require
from knoria_api.analysis import QueryFactory, source_query
from knoria_api.artifacts import ArtifactStore
from knoria_api.auth import CurrentPrincipal
from knoria_api.knowledge import Knowledge
from knoria_api.knowledge_store import KnowledgeRepository, load_snapshot
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.question_store import Question, QuestionRepository
from knoria_api.source_store import SourceRepository
from knoria_core.analysis.athena import QueryResult
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.answer import Answer, answer

# Relative dates ("어제") are the users' days.
LOCAL_ZONE = ZoneInfo("Asia/Seoul")


@dataclass
class QuestionRunner:
    questions: QuestionRepository
    knowledge: KnowledgeRepository
    artifacts: ArtifactStore
    sources: SourceRepository
    model_id: str
    model_client: Callable[[], Any] = lambda: boto3.client("bedrock-runtime")
    query_factory: QueryFactory = source_query

    def run(self, event: dict[str, Any]) -> dict[str, Any]:
        question = self.questions.get(event["project_id"], event["question_id"])
        if question is None:
            raise LookupError(f"question {event['question_id']} not found")
        try:
            finished = self._answer(question)
        except Exception as error:
            # Recorded, not raised: a retried question would run its query twice.
            finished = question.model_copy(update={"status": "failed", "error": str(error)[:1000]})
        finished.finished_at = datetime.now(UTC)
        self.questions.put(finished)
        return {"status": finished.status}

    def _answer(self, question: Question) -> Question:
        snapshot = self.snapshot(question.project_id)
        result = self.ask(question.project_id, question.question, snapshot)
        return question.model_copy(
            update={"status": result.status, "answer": result, "error": result.message}
        )

    def snapshot(self, project_id: str) -> KnowledgeSnapshot:
        version = self.knowledge.active(project_id)
        if version is None:
            raise LookupError("아직 반영된 지식이 없습니다.")
        return load_snapshot(self.artifacts, version)

    def ask(self, project_id: str, text: str, snapshot: KnowledgeSnapshot) -> Answer:
        return answer(
            text,
            snapshot,
            client=self.model_client(),
            model_id=self.model_id,
            run_sql=self.sql_runner(project_id, snapshot),
            today=datetime.now(LOCAL_ZONE).date(),
        )

    def sql_runner(
        self, project_id: str, snapshot: KnowledgeSnapshot
    ) -> Callable[[str, str], QueryResult]:
        """`run(table, sql)` runs `sql` where the source of `table` lives."""

        def run(table: str, sql: str) -> QueryResult:
            source_id = snapshot.table(table).source_id
            source = self.sources.get(project_id, source_id)
            if source is None:
                raise LookupError(f"{table}의 소스 {source_id}가 없습니다.")
            return self.query_factory(source, lambda _: None)(sql)

        return run


class QuestionStarter(Protocol):
    def start(self, question: Question) -> None: ...


class LambdaQuestionStarter:
    def __init__(self, function_name: str) -> None:
        self._name = function_name
        self._lambda = boto3.client("lambda")

    def start(self, question: Question) -> None:
        self._lambda.invoke(
            FunctionName=self._name,
            InvocationType="Event",
            Payload=json.dumps(
                {"action": "ask", "project_id": question.project_id, "question_id": question.id}
            ),
        )


class InlineQuestionStarter:
    """Answers before returning. Local development and tests."""

    def __init__(self, runner: QuestionRunner) -> None:
        self._runner = runner

    def start(self, question: Question) -> None:
        self._runner.run({"project_id": question.project_id, "question_id": question.id})


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class QuestionInput(BaseModel):
    question: Text


class QuestionList(BaseModel):
    questions: list[Question]


def _questions(request: Request) -> QuestionRepository:
    return request.app.state.questions


def _starter(request: Request) -> QuestionStarter:
    return request.app.state.question_starter


Questions = Annotated[QuestionRepository, Depends(_questions)]
Starter = Annotated[QuestionStarter, Depends(_starter)]
router = APIRouter(prefix="/projects/{project_id}/questions", tags=["questions"])


@router.post("", status_code=202)
def ask(
    project_id: str,
    body: QuestionInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    questions: Questions,
    starter: Starter,
) -> Question:
    require(projects, project_id, principal.sub, Role.VIEWER)
    if knowledge.active(project_id) is None:
        raise HTTPException(409, "아직 반영된 지식이 없습니다. 소스 분석이 끝난 뒤 질문하세요.")
    now = datetime.now(UTC)
    question = Question(
        id=f"question-{now:%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}",
        project_id=project_id,
        question=body.question,
        asked_by=principal.sub,
        asked_at=now,
        status="running",
    )
    questions.put(question)
    try:
        starter.start(question)
    except Exception as error:
        questions.put(
            question.model_copy(
                update={"status": "failed", "error": f"could not start: {error}"[:1000]}
            )
        )
        raise
    return questions.get(project_id, question.id) or question


@router.get("")
def list_questions(
    project_id: str, principal: CurrentPrincipal, projects: ProjectRepo, questions: Questions
) -> QuestionList:
    require(projects, project_id, principal.sub, Role.VIEWER)
    return QuestionList(questions=questions.list(project_id, limit=50))


@router.get("/{question_id}")
def get_question(
    project_id: str,
    question_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
) -> Question:
    require(projects, project_id, principal.sub, Role.VIEWER)
    question = questions.get(project_id, question_id)
    if question is None:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    return question
