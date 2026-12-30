import logging
import time
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any, cast

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from mcp_contract.client import McpCallError

from adapters.execution import question_starters as lambda_starters
from adapters.execution.analysis import StepFunctionsStarter, worker_query, worker_scoped_query
from adapters.execution.csv_import import StepFunctionsCsvImportStarter
from adapters.execution.document_pipeline import lambda_graph_loader
from adapters.execution.document_queue import QueuedDocumentStarter, SqsDocumentQueue
from adapters.execution.evaluations import evaluation_starter
from adapters.execution.json_import import LambdaJsonPreparer
from adapters.execution.office_renderer import docker_renderer
from adapters.execution.project_deletion import LambdaEraseStarter
from adapters.execution.republish import PublicationStarter
from adapters.execution.source_catalog import WorkerAthenaGlueConnector
from adapters.execution.table_samples import worker_samples
from adapters.execution.translation import case_preparation_starter, translation_starter
from adapters.mcp_management import McpManagement
from adapters.mcp_management_admission import DynamoManagementAdmission, MemoryManagementAdmission
from adapters.models.analysis import interpret_with_bedrock, read_references_with_bedrock
from adapters.models.bedrock import question_client
from adapters.models.document_embeddings import DIMENSIONS, DocumentEmbeddings
from adapters.models.document_pipeline import (
    document_client,
    overview_with_bedrock,
)
from adapters.models.evaluation import evaluation_client, grader
from adapters.models.translation import translate_with_bedrock
from adapters.persistence.analysis_progress import DynamoProgressRepository
from adapters.persistence.analysis_store import DynamoAnalysisRepository
from adapters.persistence.artifacts import S3ArtifactStore
from adapters.persistence.change_store import DynamoChangeRepository
from adapters.persistence.chat_store import DynamoChatRepository
from adapters.persistence.conversation_deletion import DynamoConversationDeletions
from adapters.persistence.csv_import import DynamoUploadRepository
from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
from adapters.persistence.evaluation_import_store import DynamoImportRepository
from adapters.persistence.evaluation_store import DynamoEvaluationRepository
from adapters.persistence.expansion_store import DynamoExpansionRepository
from adapters.persistence.full_result_files import S3FullResultFiles
from adapters.persistence.identifier_store import DynamoIdentifierRepository
from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
from adapters.persistence.project_deletion import S3Prefixes
from adapters.persistence.publication_jobs import DynamoPublicationJobs
from adapters.persistence.question_store import (
    DynamoConversationRepository,
    DynamoQuestionRepository,
)
from adapters.persistence.realtime_notice import DynamoNotice
from adapters.persistence.repository import DynamoProjectRepository
from adapters.persistence.search_backends import marker, search_index
from adapters.persistence.source_store import DynamoSourceRepository
from adapters.persistence.verified_store import DynamoVerifiedRepository
from adapters.warehouse.analysis import profile_source_table, source_query
from adapters.warehouse.csv_warehouse import AwsCsvWarehouse
from adapters.warehouse.source_catalog import BotoAthenaGlueConnector
from application.analysis import deadlines
from application.analysis.analysis import (
    InlineStarter,
    InterpretFn,
    Pipeline,
    ProfileFn,
    QueryFactory,
    Starter,
)
from application.analysis.analysis_store import InMemoryAnalysisRepository
from application.analysis.deadlines import Overdue
from application.analysis.progress import InMemoryProgressRepository
from application.analysis.republish import MemoryPublicationJobs, PublicationJob, Republish
from application.artifacts import InMemoryArtifactStore
from application.documents.document_pipeline import DocumentPipeline, InlineDocumentStarter
from application.documents.document_search import DocumentSearch
from application.documents.document_store import InMemoryDocumentFiles, InMemoryDocumentRepository
from application.knowledge.candidate_texts import CandidateTexts
from application.knowledge.change_store import InMemoryChangeRepository, ReviewUnavailable
from application.knowledge.chat_store import InMemoryChatRepository
from application.knowledge.column_types import ColumnTypes
from application.knowledge.display_texts import TextPreparer
from application.knowledge.document_definitions import pending as pending_definitions
from application.knowledge.document_definitions import pending_revision, usable_documents
from application.knowledge.evaluation_import_service import Registration
from application.knowledge.evaluation_import_store import InMemoryImportRepository
from application.knowledge.evaluation_store import InMemoryEvaluationRepository
from application.knowledge.expansion_decisions import ExpansionDecisions
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import ExpansionConflict, InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import (
    InMemoryKnowledgeRepository,
    NewerKnowledge,
    VersionConflict,
)
from application.knowledge.metric_readings import MetricReadings
from application.knowledge.translation import (
    InlineTranslationStarter,
    TranslateFn,
    Translation,
    TranslationStarter,
    after_publish,
)
from application.mcp_oauth.connections import Connections
from application.mcp_oauth.state import MemoryStateStore
from application.projects import current_account
from application.projects.connection_service import ConnectionService
from application.projects.csv_import import (
    CsvImportPipeline,
    InlineCsvImportStarter,
    InMemoryUploadRepository,
)
from application.projects.csv_warehouse import CsvWarehouse, JsonWarehouse
from application.projects.document_access import granted
from application.projects.json_import import JsonPreparation
from application.projects.project_deletion import InlineEraseStarter, InMemoryRecords, ProjectEraser
from application.projects.repository import (
    InMemoryProjectRepository,
    ProjectRepository,
    knowledge_languages,
)
from application.projects.source_catalog import AthenaGlueConnector
from application.projects.source_store import InMemorySourceRepository, SourceChanged
from application.projects.table_samples import SAMPLE_TIMEOUT_S, local_samples
from application.questions import question_runner, question_starters
from application.questions.conversation_deletion import InMemoryConversationDeletions
from application.questions.full_result import FullResults, InMemoryFullResultFiles
from application.questions.question_store import (
    InMemoryConversationRepository,
    InMemoryQuestionRepository,
)
from application.questions.verified_examples import ExampleIndex
from application.questions.verified_store import InMemoryVerifiedRepository
from application.refusals import Refused
from application.search.search_index import InMemorySearchIndex
from application.settings import Settings, get_settings
from core.analysis.athena import AthenaTarget
from core.knowledge.integrity_errors import KnowledgeIntegrityError
from knoria_api import (
    agent_setup,
    agent_turns,
    analyses,
    analysis_progress,
    answer_fix,
    chat,
    collection_setup,
    connections,
    context_setup,
    csp_reports,
    csv_sources,
    document_collections,
    documents,
    evaluation_imports,
    evaluation_improvements,
    evaluations,
    file_sources,
    full_results,
    gaps,
    knowledge,
    knowledge_changes,
    knowledge_chat,
    knowledge_evidence,
    knowledge_impact,
    mcp_connections,
    projects,
    prompt_screen,
    question_progress,
    questions,
    realtime,
    source_context,
    source_deletion,
    sources,
    web_sources,
)
from knoria_api.auth import Authenticator, build_authenticator

log = logging.getLogger(__name__)


def _prompt_store(settings: Settings) -> Any:
    """The prompt screen's store: deployed, the table and the artifact bucket, read back
    by every function (adapters/persistence/prompt_sets); else one in memory, which
    this process's prompts read."""
    from application.prompt_store import InMemoryPromptStore
    from core import prompts

    if settings.table_name and settings.artifact_bucket:
        from adapters.persistence.prompt_sets import PromptStore, install

        install()
        return PromptStore(settings.artifact_bucket, settings.table_name)
    store = InMemoryPromptStore()
    prompts.install_reader(store.read)
    prompts.install_activation(store.activation)
    return store


def _connections(settings: Settings) -> ConnectionService | None:
    """The managed connections (way B) of a deployed install: discovery and the provisioner
    are its functions, named by its id; none without one (locally, or the legacy install)."""
    from application.install_names import install_names

    install = install_names().install_id
    if not settings.table_name or not install:
        return None
    from adapters.execution.connection_calls import LambdaDiscovery, LambdaProvisioner
    from adapters.persistence.managed_connections import DynamoManagedConnections

    prefix = f"knoria-{install}-conn"
    return ConnectionService(
        install,
        DynamoManagedConnections(settings.table_name),
        LambdaDiscovery(f"{prefix}-discovery"),
        LambdaProvisioner(f"{prefix}-provisioner"),
    )


def create_app(
    settings: Settings | None = None,
    authenticator: Authenticator | None = None,
    project_repository: ProjectRepository | None = None,
    athena_glue: AthenaGlueConnector | None = None,
    profile_fn: ProfileFn | None = None,
    query_factory: QueryFactory | None = None,
    interpret_fn: InterpretFn | None = None,
    csv_warehouse: CsvWarehouse | None = None,
    model_client: Callable[[], Any] | None = None,
    translate_fn: TranslateFn | None = None,
    managed_connections: ConnectionService | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="Knoria API")
    from knoria_api.knowledge_read_cache import KnowledgeReadCache

    app.state.knowledge_read_cache = KnowledgeReadCache()
    app.state.connection_settings = settings
    app.state.authenticator = authenticator or build_authenticator(settings)
    app.state.artifacts = (
        S3ArtifactStore(settings.artifact_bucket)
        if settings.artifact_bucket
        else InMemoryArtifactStore()
    )
    app.state.json_manifest_delete = (
        S3Prefixes(settings.artifact_bucket).delete_prefix
        if settings.artifact_bucket
        else app.state.artifacts.delete
    )
    # A folder of the artifacts, every version of each file in it (a source deleted).
    app.state.artifact_folders = (
        S3Prefixes(settings.artifact_bucket).delete_prefix
        if settings.artifact_bucket
        else app.state.artifacts.delete_prefix
    )
    app.state.prompt_store = _prompt_store(settings)
    app.state.evaluations = (
        DynamoEvaluationRepository(settings.table_name, app.state.artifacts)
        if settings.table_name
        else InMemoryEvaluationRepository()
    )
    app.state.evaluation_start = (
        evaluation_starter(settings.evaluation_function_name)
        if settings.evaluation_function_name
        else None
    )
    app.state.analysis_progress = (
        DynamoProgressRepository(settings.table_name)
        if settings.table_name
        else InMemoryProgressRepository()
    )
    app.state.mcp_management_admission = (
        DynamoManagementAdmission(settings.table_name)
        if settings.table_name
        else MemoryManagementAdmission()
    )
    oauth_state = (
        MemoryStateStore() if settings.auth_mode == "dev" and not settings.table_name else None
    )
    app.state.mcp_connections = (
        McpManagement(settings.mcp_management_function_name)
        if settings.mcp_management_function_name
        else Connections(oauth_state, lambda: int(time.time()))
        if oauth_state is not None
        else None
    )
    if settings.table_name:
        app.state.projects = project_repository or DynamoProjectRepository(settings.table_name)
        app.state.sources = DynamoSourceRepository(
            settings.table_name,
            artifacts=app.state.artifacts,
            manifest_writes=settings.source_manifest_writes,
        )
        app.state.analyses = DynamoAnalysisRepository(settings.table_name, app.state.artifacts)
        app.state.csv_uploads = DynamoUploadRepository(settings.table_name)
        app.state.knowledge = DynamoKnowledgeRepository(settings.table_name)
        app.state.questions = DynamoQuestionRepository(
            settings.table_name,
            app.state.artifacts,
            membership_writes=settings.membership_writes,
            max_running=settings.max_running_questions,
        )
        app.state.conversations = DynamoConversationRepository(settings.table_name)
        app.state.knowledge_changes = DynamoChangeRepository(settings.table_name)
        app.state.identifiers = DynamoIdentifierRepository(settings.table_name)
        app.state.expansion_records = DynamoExpansionRepository(settings.table_name)
        app.state.knowledge_chats = DynamoChatRepository(settings.table_name)
        app.state.documents = DynamoDocumentRepository(settings.table_name)
        app.state.verified = DynamoVerifiedRepository(settings.table_name)
    else:
        app.state.projects = project_repository or InMemoryProjectRepository()
        if isinstance(app.state.projects, InMemoryProjectRepository):
            # As the deployed repository reads them in its own table (scope_of).
            app.state.projects.granted_documents = lambda project, user: granted(
                app.state.expansion_records,
                app.state.document_collection_records,
                app.state.documents,
                project,
                user,
            )
        app.state.sources = InMemorySourceRepository()
        app.state.analyses = InMemoryAnalysisRepository()
        app.state.csv_uploads = InMemoryUploadRepository()
        app.state.knowledge = InMemoryKnowledgeRepository()
        app.state.analyses.source_epoch = app.state.knowledge.source_epoch
        app.state.questions = InMemoryQuestionRepository(
            membership_writes=settings.membership_writes
        )
        app.state.conversations = InMemoryConversationRepository()
        app.state.knowledge_changes = InMemoryChangeRepository(app.state.knowledge)
        app.state.identifiers = InMemoryIdentifierRepository(app.state.knowledge.source_epoch)
        app.state.expansion_records = InMemoryExpansionRepository(
            app.state.knowledge.source_epoch.lock
        )
        app.state.knowledge.registry_revision = lambda project: (
            row.revision if (row := app.state.expansion_records.get(project, "SEMANTIC")) else 0
        )
        app.state.knowledge.registry_guard = lambda project, key: (
            row.revision if (row := app.state.expansion_records.get(project, key)) else 0
        )
        app.state.knowledge_chats = InMemoryChatRepository()
        app.state.documents = InMemoryDocumentRepository()
        app.state.documents.source_epoch = app.state.knowledge.source_epoch
        app.state.documents._lock = app.state.knowledge.source_epoch.lock
        app.state.verified = InMemoryVerifiedRepository()
    app.state.expansion_registry = ExpansionRegistry(
        app.state.expansion_records, app.state.artifacts
    )
    from adapters.persistence.evaluation_improvements import DynamoImprovementRepository
    from application.knowledge.evaluation_improvement_store import ImprovementStore

    app.state.evaluation_improvements = ImprovementStore(
        DynamoImprovementRepository(settings.table_name)
        if settings.table_name
        else app.state.expansion_records,
        app.state.artifacts,
        open_project=lambda project: app.state.projects.get(project) is not None,
        erase=app.state.json_manifest_delete,
    )
    if not settings.table_name:
        app.state.evaluations._lock = app.state.knowledge.source_epoch.lock
        app.state.knowledge.document_guard = app.state.documents.publication_guard
        app.state.knowledge.rejection_guard = lambda project, scope, key: bool(
            app.state.knowledge_changes.rejected(project, scope, [key])
        )

        def evaluation_guard(project: str, key: str) -> int:
            if key == "EVALMETA#references":
                return int(app.state.evaluations.reference_revision(project))
            kind, _, id = key.partition("#")
            found = (
                app.state.evaluations.get_run(project, id)
                if kind == "EVALRUN"
                else app.state.evaluations.case(project, id)
            )
            return found.revision if found is not None else 0

        app.state.knowledge.evaluation_guard = evaluation_guard
    app.state.expansion_decisions = ExpansionDecisions(
        app.state.expansion_registry, app.state.identifiers
    )
    from application.knowledge.review_lifecycle import attach_review_lifecycle

    app.state.review_lifecycle = attach_review_lifecycle(
        app.state.knowledge,
        app.state.artifacts,
        app.state.expansion_registry,
        app.state.knowledge_changes,
        app.state.identifiers,
    )
    # Words prepared in the project's other languages where they are made (a document's
    # analysis, a proposal registered): the knowledge's translator, a test's translate_fn.
    app.state.text_preparer = TextPreparer(
        translate_fn or translate_with_bedrock(settings.llm_model_id), settings.llm_model_id
    )
    app.state.expansion_intake = (
        ExpansionIntake(
            app.state.expansion_registry,
            settings.knowledge_review_mode,
            app.state.identifiers,
            app.state.knowledge,
            texts=CandidateTexts(
                app.state.text_preparer,
                lambda project_id: knowledge_languages(app.state.projects, project_id),
            ),
        )
        if settings.knowledge_review_mode != "legacy"
        else None
    )

    @app.exception_handler(ExpansionConflict)
    def _expansion_changed(_request: Request, error: ExpansionConflict) -> JSONResponse:
        return JSONResponse(
            status_code=409, content={"detail": str(error), "code": "knowledge.review_changed"}
        )

    realtime.attach(app, settings)
    # A job past its deadline reads as failed wherever it is read from here (deadlines.py).
    # Settled records written back, guarded: the API writes questions, runs and documents.
    app.state.questions = Overdue(app.state.questions, deadlines.question, keep=True)
    app.state.analyses = Overdue(app.state.analyses, deadlines.run, keep=True)
    app.state.documents = Overdue(app.state.documents, deadlines.document, keep=True)
    app.state.sources = Overdue(app.state.sources, deadlines.source)
    # Customer accounts are reached from the worker, whose role they trust; the API's own
    # role holds no such access. Locally and in tests this process reaches them itself.
    app.state.athena_glue = athena_glue or (
        WorkerAthenaGlueConnector(settings.source_function_name)
        if settings.source_function_name
        else BotoAthenaGlueConnector(
            settings.trusted_roles,
            lambda project_id: current_account.databases(
                project_id, app.state.projects, app.state.sources
            ),
            settings,
        )
    )
    app.state.analysis_budget_bytes = settings.analysis_budget_bytes
    # Managed JDBC connections (way B), in their own functions and roles; none without them.
    app.state.connections = managed_connections or _connections(settings)
    graph_loader = lambda_starters.graph_loader(settings.graph_loader_function_name)
    # The knowledge's words in the project's other languages, after each version that
    # changes it: in the worker when there is one; else here, the model in a thread of its
    # own (a test's translate_fn in the call).
    translations: TranslationStarter
    if settings.source_function_name:
        translations = translation_starter(settings.source_function_name)
    else:
        translations = InlineTranslationStarter(
            Translation(
                artifacts=app.state.artifacts,
                knowledge=app.state.knowledge,
                projects=app.state.projects,
                translate=translate_fn or translate_with_bedrock(settings.llm_model_id),
                model_id=settings.llm_model_id,
                load_graph=graph_loader,
                changed=(
                    DynamoNotice(settings.table_name).knowledge
                    if settings.table_name
                    else lambda project: realtime.knowledge_changed(app, project)
                ),
            ),
            background=translate_fn is None,
        )
    app.state.translations = translations
    starter: Starter
    if settings.analysis_state_machine_arn:
        starter = StepFunctionsStarter(settings.analysis_state_machine_arn)
    else:
        pipeline = Pipeline(
            app.state.analyses,
            app.state.sources,
            app.state.artifacts,
            profile_fn=profile_fn or profile_source_table,
            query_factory=query_factory or source_query,
            interpret_fn=interpret_fn or interpret_with_bedrock,
            # A test's own interpretation asks no model: nor does this then.
            references_fn=read_references_with_bedrock
            if settings.read_references and interpret_fn is None
            else None,
            knowledge=app.state.knowledge,
            identifiers=app.state.identifiers,
            expansion=app.state.expansion_intake,
            readings=MetricReadings(app.state.expansion_records),
            semantics_budget_share=settings.semantics_budget_share,
            questions=app.state.questions,
            languages=lambda project_id: knowledge_languages(app.state.projects, project_id),
            translations=lambda project_id: app.state.translations(project_id),
            context_for_run=lambda run: app.state.source_context.for_run(run),
            context_current=lambda run, revision: app.state.source_context.current(run, revision),
            progress=app.state.analysis_progress,
        )
        starter = InlineStarter(pipeline)
    app.state.analysis_starter = starter
    app.state.republish = Republish(
        DynamoPublicationJobs(settings.table_name)
        if settings.table_name
        else MemoryPublicationJobs(),
        app.state.analyses,
        app.state.sources,
        app.state.knowledge,
    )
    if settings.analysis_state_machine_arn:
        app.state.publication_starter = PublicationStarter(settings.analysis_state_machine_arn)
    else:

        def publish_inline(job: PublicationJob) -> None:
            service: Republish = app.state.republish
            event: dict[str, Any] = {"project_id": job.project_id, "job_id": job.id, "round": 0}
            try:
                while True:
                    made = service.publish(event, pipeline)
                    if not made["continue"]:
                        break
                    event["round"] = made["round"]
                graph_loader(job.project_id, made["version"])
                service.finish(event)
            except Exception:
                service.finish(event, failed=True)
                raise

        app.state.publication_starter = publish_inline

    app.state.csv_max_file_bytes = settings.csv_max_file_bytes
    app.state.document_max_bytes = settings.document_max_bytes
    app.state.csv_warehouse = csv_warehouse or (
        AwsCsvWarehouse(
            settings.datalake_bucket,
            AthenaTarget(
                workgroup=settings.csv_workgroup, output_location=settings.csv_query_output
            ),
        )
        if settings.datalake_bucket
        else None
    )
    if settings.csv_import_state_machine_arn:
        app.state.csv_import_starter = StepFunctionsCsvImportStarter(
            settings.csv_import_state_machine_arn, settings.file_import_state_machine_arn
        )
    elif app.state.csv_warehouse is not None:
        app.state.csv_import_starter = InlineCsvImportStarter(
            CsvImportPipeline(
                app.state.sources,
                app.state.csv_uploads,
                app.state.csv_warehouse,
                app.state.artifacts,
                app.state.analyses,
                settings.analysis_budget_bytes,
                context_ready=lambda source: app.state.source_context.capture_ready(source),
                context_pin=lambda run: app.state.source_context.pin(run),
                column_types=ColumnTypes(
                    app.state.knowledge,
                    app.state.artifacts,
                    lambda project_id, version: app.state.published(project_id, version),
                ),
            ),
            starter,
        )
    else:
        app.state.csv_import_starter = None

    app.state.file_uploads = settings.file_uploads or (
        settings.auth_mode == "dev"
        and not settings.table_name
        and not settings.source_function_name
    )
    # Deployed, preparation runs on its own worker (KNORIA_JSON_FUNCTION_NAME), never on
    # the shared one whose questions and imports a 1 GiB file would crowd out.
    app.state.json_preparer = (
        LambdaJsonPreparer(settings.json_function_name)
        if settings.json_function_name
        else None
        if settings.source_function_name
        else JsonPreparation(
            app.state.csv_uploads,
            cast(JsonWarehouse, app.state.csv_warehouse),
            app.state.artifacts,
            lambda project_id: app.state.projects.get(project_id) is not None,
            delete_manifest=app.state.json_manifest_delete,
        )
        if app.state.csv_warehouse is not None
        else None
    )

    app.state.graph_loader = graph_loader
    # After a person's change publishes a version: its graph, then its other languages'
    # words. Each read from app.state when it runs (a test may put its own there).
    app.state.published = after_publish(
        lambda project_id, version: app.state.graph_loader(project_id, version),
        lambda project_id: app.state.translations(project_id),
        lambda project_id: knowledge_languages(app.state.projects, project_id),
    )
    runner = question_runner.QuestionRunner(
        app.state.questions,
        app.state.knowledge,
        app.state.artifacts,
        app.state.sources,
        settings.llm_model_id,
        query_factory=source_query,
        model_client=model_client or question_client,
        models=settings.model_choices,
        changes=app.state.knowledge_changes,
        spec_engine=settings.spec_engine,
        membership_writes=settings.membership_writes,
        split_questions=settings.split_questions,
    )
    if query_factory:
        runner.query_factory = query_factory
    elif settings.source_function_name:
        runner.query_factory = worker_query(
            settings.source_function_name, settings.question_scan_limit_bytes
        )
        if settings.scope_engine:
            runner.scoped_query = worker_scoped_query(
                settings.source_function_name, settings.question_scan_limit_bytes
            )
    runner.scopes = app.state.projects.scope_of
    runner.verified = app.state.verified
    runner.definitions = lambda project_id: pending_definitions(
        app.state.expansion_records,
        project_id,
        with_decisions=True,
        usable=usable_documents(app.state.document_reads, app.state.expansion_records),
    )
    runner.definitions_revision = pending_revision(app.state.expansion_records, app.state.knowledge)
    runner.documents = lambda project_id: app.state.document_reads.list(project_id)
    # The API learns a confirmed term itself; questions are answered in the worker.
    from application.questions.answer_wording import AnswerTranslator

    app.state.answer_translation_enabled = settings.answer_translation
    app.state.answer_translator = AnswerTranslator(runner.model_client, runner.model_id)
    from application.knowledge.term_meanings import TermMeanings

    # Two documents' definitions of a term compared on a person's request (connections).
    app.state.term_meanings = TermMeanings(
        app.state.artifacts, runner.model_client, runner.model_id
    )
    app.state.question_runner = runner
    app.state.table_samples = (
        local_samples(app.state.artifacts, query_factory)
        if query_factory
        else worker_samples(settings.source_function_name)
        if settings.source_function_name
        else local_samples(app.state.artifacts, partial(source_query, timeout_s=SAMPLE_TIMEOUT_S))
    )
    app.state.evaluation_model_client = model_client or evaluation_client
    app.state.evaluation_grader = grader(app.state.evaluation_model_client, runner.model_id)
    # Whether a person may stop a question while it runs (Settings.stop_questions).
    app.state.stop_questions = settings.stop_questions
    app.state.plan_ahead = settings.plan_ahead
    app.state.full_result_files = (
        S3FullResultFiles(settings.artifact_bucket)
        if settings.artifact_bucket
        else InMemoryFullResultFiles()
    )
    app.state.question_starter = (
        lambda_starters.LambdaQuestionStarter(settings.question_function_name)
        if settings.question_function_name
        else question_starters.InlineQuestionStarter(
            runner, full_results=FullResults(runner, app.state.full_result_files)
        )
    )

    app.state.document_files = (
        S3DocumentFiles(settings.document_bucket)
        if settings.document_bucket
        else InMemoryDocumentFiles()
    )
    context_setup.attach(app, settings)
    app.state.source_context_records = realtime.observed(
        app.state.source_context_records, "source_context", realtime.local(app)
    )
    app.state.source_context.records = app.state.source_context_records
    app.state.evaluation_imports = (
        DynamoImportRepository(settings.table_name, app.state.artifacts)
        if settings.table_name
        else InMemoryImportRepository()
    )
    app.state.evaluation_imports = realtime.observed(
        app.state.evaluation_imports, "evaluation_import", realtime.local(app)
    )
    from knoria_api.evaluation_improvement_sources import remember_reference

    app.state.evaluation_registration = Registration(
        app.state.evaluation_imports,
        app.state.evaluations,
        app.state.document_files,
        app.state.projects,
        remember_source=lambda project, origin, digest: remember_reference(
            app.state, project, origin, digest
        ),
    )
    app.state.document_graph_loader = lambda_graph_loader(settings.graph_loader_function_name)
    # Deployed, the API searches the index and deletes a deleted document's records; the
    # worker writes them. Locally (no collection) all are in memory, inline analysis too.
    searched = search_index(settings, search=True, delete=True, interactive=True)
    # The gap queue groups questions alike by these (gap_queue): Nova, as documents are.
    app.state.question_embeddings = DocumentEmbeddings(
        settings.document_embedding_model, settings.document_embedding_region, interactive=True
    )
    # A confirmed case's records (verified_examples): written by the worker after it is
    # kept (prepare_case, started here), deleted here with the case.
    app.state.case_index = ExampleIndex(
        searched if searched is not None else InMemorySearchIndex(DIMENSIONS).index(),
        app.state.question_embeddings,
    )
    app.state.prepare_case = (
        case_preparation_starter(settings.source_function_name)
        if settings.source_function_name and settings.knowledge_search
        else None
    )
    app.state.document_search = DocumentSearch(
        app.state.documents,
        app.state.document_files,
        DocumentEmbeddings(
            settings.document_embedding_model, settings.document_embedding_region, interactive=True
        ),
        settings.document_embedding_model,
        searched if searched is not None else InMemorySearchIndex(DIMENSIONS).index(),
        indexed_as=marker(settings),
    )
    if settings.document_queue_url:
        app.state.document_starter = QueuedDocumentStarter(
            SqsDocumentQueue(
                settings.document_queue_url,
                settings.table_name,
                settings.document_queue_dispatcher_arn,
                settings.document_lanes,
            )
        )
    else:
        app.state.document_starter = InlineDocumentStarter(
            DocumentPipeline(
                app.state.documents,
                app.state.document_files,
                app.state.artifacts,
                app.state.knowledge,
                settings.llm_model_id,
                tier_models=settings.document_tier_models,
                about_model=settings.document_about_model,
                expansion=app.state.expansion_intake,
                summary_invoke=overview_with_bedrock(settings.llm_model_id),
                render_office=(
                    docker_renderer(settings.document_renderer_image, app.state.document_files)
                    if settings.auth_mode == "dev"
                    else None
                ),
                index_document=app.state.document_search.index,
                retire_index=app.state.document_search.retire,
                promote_index=app.state.document_search.promote,
                graph_loader=app.state.document_graph_loader,
                sources=app.state.sources,
                query_factory=source_query,
                model_client=document_client,
                languages=lambda project_id: knowledge_languages(app.state.projects, project_id),
                texts=app.state.text_preparer,
                material_purpose=app.state.source_context_records.purpose,
                on_ready=(
                    None
                    if settings.source_context_state_machine_arn
                    else app.state.source_context.document_finished
                ),
            )
        )

    collection_setup.attach(app, settings)
    # The documents' missing words in the project's other languages: a round in the worker
    # when there is one; else here, with the pipeline analyzing documents in this process.
    from adapters.execution.translation import document_translation_starter
    from application.documents.document_translation import (
        DocumentTranslation,
        InlineDocumentTranslationStarter,
    )

    inline_pipeline = getattr(app.state.document_starter, "_pipeline", None)
    app.state.document_translations = (
        document_translation_starter(settings.source_function_name)
        if settings.source_function_name or inline_pipeline is None
        else InlineDocumentTranslationStarter(
            DocumentTranslation(
                documents=getattr(app.state, "document_reads", app.state.documents),
                artifacts=app.state.artifacts,
                languages=lambda project_id: knowledge_languages(app.state.projects, project_id),
                prepare=inline_pipeline.prepare_texts,
            )
        )
    )
    # The documents analysed before any table's knowledge was published, registered again
    # on the knowledge a table analysis publishes: the worker's job (documents_before_
    # tables), here when the analysis and the documents both run in this process.
    analysis_pipeline = getattr(app.state.analysis_starter, "_pipeline", None)
    if settings.question_function_name:
        from adapters.execution.lambdas import start as invoke_worker

        def backfill_fields(project: str) -> None:
            invoke_worker(
                settings.question_function_name,
                {
                    "action": "document_field_dictionaries",
                    "project_id": project,
                },
            )

        def read_calculations(project: str, document: str) -> None:
            invoke_worker(
                settings.question_function_name,
                {"action": "document_bearings", "project_id": project, "document_id": document},
            )
    else:
        from application.documents.field_dictionaries import backfill as backfill_document_fields

        def backfill_fields(project: str) -> None:
            backfill_document_fields(app.state.source_knowledge, project)

        def read_calculations(project: str, document: str) -> None:
            if pipeline := getattr(app.state.document_starter, "_pipeline", None):
                pipeline.bearings_round(project, document)

    app.state.backfill_document_fields = backfill_fields
    from application.documents.documents_gone import DocumentsGone

    # A document deleted, or a page an import took away: what was read with it, read again.
    app.state.documents_gone = DocumentsGone(
        app.state.expansion_records, app.state.document_reads, read_calculations
    )
    app.state.document_collections.documents_gone = app.state.documents_gone
    if analysis_pipeline is not None:
        analysis_pipeline.document_field_backfill = backfill_fields
    if (
        analysis_pipeline is not None
        and inline_pipeline is not None
        and app.state.expansion_intake is not None
    ):
        from application.documents.documents_before_tables import DocumentsBeforeTables

        before_tables = DocumentsBeforeTables(
            app.state.expansion_intake.registry.records, inline_pipeline.register_again
        )

        def documents_before_tables(project_id: str) -> None:
            before_tables.run(project_id)

        analysis_pipeline.documents_before_tables = documents_before_tables
    from adapters.persistence.project_graph_runtime import attach as attach_project_graph

    attach_project_graph(app, settings)
    from application.documents.field_dictionaries import FieldDictionaries

    runner.field_dictionaries = FieldDictionaries(
        app.state.expansion_records, app.state.document_reads, app.state.document_access
    )

    # A deleted project is erased in the worker, which reaches every store it wrote to.
    app.state.project_eraser = (
        LambdaEraseStarter(settings.question_function_name)
        if settings.question_function_name
        else InlineEraseStarter(
            ProjectEraser(
                sources=app.state.sources,
                documents=app.state.documents,
                records=InMemoryRecords(app.state.projects),
                files=[(app.state.document_files, "projects/")],
            )
        )
    )

    @app.middleware("http")
    async def _logged(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """One line per request: the route (its template, not the ids in it), how it went."""
        started = time.monotonic()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        finally:
            route = request.scope.get("route")
            context = request.scope.get("aws.context")
            log.info(
                "request",
                extra={
                    "method": request.method,
                    "route": getattr(route, "path", request.url.path),
                    "status": status,
                    "ms": int((time.monotonic() - started) * 1000),
                    "project": request.path_params.get("project_id", ""),
                    "question_id": request.path_params.get("question_id")
                    or getattr(request.state, "question_id", ""),
                    "turn_id": request.path_params.get("turn_id", ""),
                    "actor": getattr(request.state, "actor", ""),
                    "request_id": getattr(context, "aws_request_id", ""),
                },
            )
        return response

    @app.exception_handler(VersionConflict)
    def _conflict(_request: Request, _error: VersionConflict) -> JSONResponse:
        # Another change became the active knowledge first; this one was not written.
        return JSONResponse(
            {"detail": "지식이 방금 다른 변경으로 바뀌었습니다. 새 지식에서 다시 시도하세요."},
            status_code=409,
        )

    @app.exception_handler(ReviewUnavailable)
    def _review_unavailable(_request: Request, error: ReviewUnavailable) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=503)

    @app.exception_handler(KnowledgeIntegrityError)
    def _integrity(_request: Request, error: KnowledgeIntegrityError) -> JSONResponse:
        return JSONResponse({"detail": error.detail}, status_code=422)

    @app.exception_handler(SourceChanged)
    def _source_changed(_request: Request, _error: SourceChanged) -> JSONResponse:
        return JSONResponse(
            {"detail": "소스가 다른 작업으로 변경되었습니다. 새로 읽고 다시 시도해 주세요."},
            status_code=409,
        )

    @app.exception_handler(NewerKnowledge)
    def _newer(_request: Request, error: NewerKnowledge) -> JSONResponse:
        # Rolled back to: the knowledge stays as the newer release wrote it.
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(Refused)
    def _refused(_request: Request, error: Refused) -> JSONResponse:
        # A flow's refusal (application.refusals), answered as an HTTPException is.
        return JSONResponse(
            {"detail": error.detail},
            status_code=error.status_code,
            headers={"Retry-After": "5"} if error.status_code == 429 else None,
        )

    @app.exception_handler(McpCallError)
    def _mcp_refused(_request: Request, error: McpCallError) -> JSONResponse:
        return JSONResponse(
            {"detail": error.detail},
            status_code=error.status,
            headers={"Retry-After": "5"} if error.status == 429 else None,
        )

    # Browsers report CSP violations without signing in; each address is rate limited.
    app.state.csp_reports = csp_reports.TokenBucket()

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(projects.router)
    app.include_router(mcp_connections.router)
    app.include_router(sources.router)
    app.include_router(source_deletion.router)
    app.include_router(connections.router)
    app.include_router(analyses.router)
    app.include_router(analysis_progress.router)
    app.include_router(csv_sources.router)
    app.include_router(file_sources.router)
    app.include_router(source_context.router)
    app.include_router(knowledge.router)
    app.include_router(questions.router)
    app.include_router(full_results.router)
    app.include_router(question_progress.router)
    app.include_router(realtime.router)
    app.include_router(chat.router)
    agent_setup.attach(app, settings)
    app.state.conversation_deletions = (
        DynamoConversationDeletions(
            settings.table_name,
            S3Prefixes(settings.artifact_bucket).delete_prefix
            if settings.artifact_bucket
            else lambda _folder: None,
        )
        if settings.table_name
        else InMemoryConversationDeletions(
            app.state.conversations, app.state.questions, app.state.agent_service.turns
        )
    )
    app.include_router(agent_turns.router)
    app.include_router(knowledge_changes.router)
    from knoria_api import concept_definitions, knowledge_decisions, project_graph, source_knowledge

    app.include_router(source_knowledge.router)
    app.include_router(project_graph.router)
    app.include_router(concept_definitions.router)
    app.include_router(knowledge_decisions.router)
    from knoria_api import expansion, expansion_tools

    app.include_router(expansion.router)
    app.include_router(expansion_tools.router)
    app.include_router(knowledge_evidence.router)
    app.include_router(knowledge_chat.router)
    app.include_router(knowledge_impact.router)
    app.include_router(gaps.router)
    app.include_router(answer_fix.router)
    app.include_router(evaluations.router)
    app.include_router(evaluation_imports.router)
    app.include_router(documents.router)
    app.include_router(document_collections.router)
    app.include_router(web_sources.router)
    app.include_router(csp_reports.router)
    app.include_router(prompt_screen.router)
    app.include_router(evaluation_improvements.router)
    return app
