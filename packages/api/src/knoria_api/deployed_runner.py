"""The question runner as it is deployed: the worker's and the answerer's are built here,
so a question is answered with the same stores, paths and settings wherever it runs.

What differs is where each reaches from: the worker runs its SQL itself (its role is
the one customer accounts trust) and starts a part as a run of its own; the answerer
runs its SQL through the worker and starts a part in it (deployed_runner's arguments).
"""

from collections.abc import Callable

from knoria_api.analysis import QueryFactory, ScopedQuery
from knoria_api.artifacts import S3ArtifactStore
from knoria_api.change_store import DynamoChangeRepository
from knoria_api.deadlines import Overdue, question
from knoria_api.document_store import DynamoDocumentRepository
from knoria_api.evidence import graph_evidence, with_evidence
from knoria_api.knowledge_store import DynamoKnowledgeRepository
from knoria_api.paths import lambda_translator
from knoria_api.question_runner import QuestionRunner
from knoria_api.question_store import DynamoQuestionRepository, Question
from knoria_api.repository import DynamoProjectRepository
from knoria_api.settings import Settings
from knoria_api.source_store import DynamoSourceRepository
from knoria_api.verified_store import DynamoVerifiedRepository


def deployed_runner(
    settings: Settings,
    *,
    query_factory: QueryFactory,
    scoped_query: ScopedQuery | None,
    start_part: Callable[[Question], None] | None,
    project_open: Callable[[str], bool],
) -> QuestionRunner:
    """`query_factory`, `scoped_query`: where the question's SQL runs, and a scoped
    member's held to their session policy (None: the firewall's alone). `start_part`: how
    a part of a split question is started as a run of its own."""
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    return QuestionRunner(
        # Read as the API reads it: a question past its deadline is not answered.
        questions=Overdue(
            DynamoQuestionRepository(settings.table_name, artifacts), question, keep=True
        ),
        project_open=project_open,
        knowledge=DynamoKnowledgeRepository(settings.table_name),
        artifacts=artifacts,
        sources=DynamoSourceRepository(settings.table_name),
        model_id=settings.llm_model_id,
        models=settings.model_choices,
        changes=DynamoChangeRepository(settings.table_name),
        scopes=DynamoProjectRepository(settings.table_name).scope_of,
        translate=(
            lambda_translator(settings.ontop_function_name)
            if settings.ontop_function_name
            else None
        ),
        verified=DynamoVerifiedRepository(settings.table_name),
        spec_engine=settings.spec_engine,
        split_questions=settings.split_questions,
        start_part=start_part,
        plan=settings.plan,
        query_factory=query_factory,
        scoped_query=scoped_query,
        evidence=with_evidence(
            graph_evidence(
                settings.graph_reader_function_name,
                DynamoDocumentRepository(settings.table_name),
            )
            if settings.graph_reader_function_name
            else None
        ),
    )
