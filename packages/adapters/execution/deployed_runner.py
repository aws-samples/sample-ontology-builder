"""The question runner as it is deployed: the worker's and the answerer's are built here,
so a question is answered with the same stores, paths and settings wherever it runs.

What differs is where each reaches from: the worker runs its SQL itself (its role is
the one customer accounts trust) and starts a part as a run of its own; the answerer
runs its SQL through the worker and starts a part in it (deployed_runner's arguments).
"""

from collections.abc import Callable
from functools import partial

from adapters.execution.evidence import KeptSheets, graph_evidence, graph_rules
from adapters.execution.named_rules import named_rules
from adapters.execution.paths import lambda_translator
from adapters.models.bedrock import exploring_client, question_client
from adapters.models.document_embeddings import DocumentEmbeddings
from adapters.persistence.artifacts import S3ArtifactStore
from adapters.persistence.change_store import DynamoChangeRepository
from adapters.persistence.document_collections import DynamoCollectionReader
from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
from adapters.persistence.expansion_store import DynamoExpansionReader
from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
from adapters.persistence.question_store import DynamoQuestionRepository
from adapters.persistence.repository import DynamoProjectRepository
from adapters.persistence.search_backends import backend, search_index
from adapters.persistence.source_store import DynamoSourceRepository
from adapters.persistence.verified_store import DynamoVerifiedRepository
from application.analysis.analysis import QueryFactory, ScopedQuery
from application.analysis.deadlines import Overdue, question
from application.documents.collection_store import RecentDocuments, VisibleDocuments
from application.documents.field_dictionaries import FieldDictionaries
from application.documents.source_knowledge import usable_claim_documents
from application.knowledge.declined_definitions import DeclinedDefinitions
from application.knowledge.document_definitions import pending as pending_definitions
from application.knowledge.document_definitions import pending_revision, usable_documents
from application.knowledge.knowledge_search import KnowledgeSearch
from application.projects.document_access import DocumentAccess
from application.questions.evidence import with_evidence
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import Question
from application.settings import Settings
from core.query.explore import Limits


def deployed_runner(
    settings: Settings,
    *,
    query_factory: QueryFactory,
    scoped_query: ScopedQuery | None,
    start_part: Callable[[Question], None] | None,
    project_open: Callable[[str], bool],
    request_index: Callable[[str], None] | None = None,
    parts_here: bool = False,
) -> QuestionRunner:
    """`query_factory`, `scoped_query`: where the question's SQL runs, and a scoped
    member's held to their session policy (None: the firewall's alone). `start_part`: how
    a part of a split question is started as a run of its own; `parts_here`: its first
    parts are answered in the question's run instead. `request_index`: how the knowledge
    index is asked to be brought to a project's active version."""
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    searched = search_index(settings, search=True) if settings.knowledge_search else None
    knowledge_search = (
        KnowledgeSearch(
            artifacts,
            searched,
            DocumentEmbeddings(
                settings.document_embedding_model,
                settings.document_embedding_region,
                interactive=True,
            ),
            settings.document_embedding_model,
            backend=backend(settings),
        )
        if searched is not None
        else None
    )
    expansion = DynamoExpansionReader(settings.table_name)
    documents = DynamoDocumentRepository(settings.table_name)
    versions = DynamoKnowledgeRepository(settings.table_name)
    projects = DynamoProjectRepository(settings.table_name)
    # What a question's rules and its evidence read of the documents: listed once for both.
    current_documents = VisibleDocuments(documents, DynamoCollectionReader(settings.table_name))
    visible_documents = RecentDocuments(current_documents)
    # And read from the files their graphs are written from, once for both too.
    files = S3DocumentFiles(settings.document_bucket) if settings.document_bucket else None
    sheets = KeptSheets(files) if files is not None else None
    return QuestionRunner(
        # Read as the API reads it: a question past its deadline is not answered.
        questions=Overdue(
            DynamoQuestionRepository(
                settings.table_name,
                artifacts,
                membership_writes=settings.membership_writes,
                max_running=settings.max_running_questions,
            ),
            question,
            keep=True,
        ),
        project_open=project_open,
        knowledge=versions,
        artifacts=artifacts,
        sources=DynamoSourceRepository(settings.table_name),
        model_id=settings.llm_model_id,
        model_client=question_client,
        models=settings.model_choices,
        changes=DynamoChangeRepository(settings.table_name),
        scopes=projects.scope_of,
        field_dictionaries=FieldDictionaries(
            expansion, current_documents, DocumentAccess(projects, expansion)
        ),
        translate=(
            lambda_translator(settings.ontop_function_name, settings.ontop_timeout_s)
            if settings.ontop_function_name
            else None
        ),
        ontop_skip_after_error=settings.ontop_skip_after_error,
        verified=DynamoVerifiedRepository(settings.table_name),
        definitions=partial(
            pending_definitions,
            expansion,
            with_decisions=True,
            usable=usable_documents(current_documents, expansion),
        ),
        definitions_revision=pending_revision(expansion, versions),
        documents=visible_documents.list,
        spec_engine=settings.spec_engine,
        membership_writes=settings.membership_writes,
        split_questions=settings.split_questions,
        parts_at_once=settings.parts_at_once,
        start_part=start_part,
        parts_here=parts_here,
        knowledge_search=knowledge_search,
        request_index=request_index if knowledge_search is not None else None,
        select_always=settings.knowledge_selection == "all",
        lean_linking=settings.knowledge_linking == "lean",
        lean_paths=settings.lean_paths,
        second_look=settings.second_look,
        sql_findings=settings.sql_findings,
        explore=Limits() if settings.explore_sql else None,
        explore_scan_bytes=settings.question_scan_limit_bytes,
        patient_client=exploring_client,
        query_factory=query_factory,
        scoped_query=scoped_query,
        evidence=with_evidence(
            graph_evidence(
                settings.graph_reader_function_name,
                visible_documents,
                claims=partial(usable_claim_documents, expansion),
                sheets=sheets,
            )
            if settings.graph_reader_function_name
            else None
        ),
        named_rules=(
            named_rules(visible_documents, files, claims=partial(usable_claim_documents, expansion))
            if settings.named_rules and files is not None
            else None
        ),
        graph_rules=(
            graph_rules(
                settings.graph_reader_function_name,
                visible_documents,
                claims=partial(usable_claim_documents, expansion),
                sheets=sheets,
                declined=DeclinedDefinitions(expansion),
            )
            if settings.graph_reader_function_name
            else None
        ),
    )
