"""Worker Lambda. `action` selects a stage of analysis, CSV import or document analysis,
or answers a question."""

import json
import logging
import math
import os
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime
from functools import cache, partial
from typing import Any

import boto3

from adapters.execution import logs
from adapters.execution.deployed_runner import deployed_runner
from adapters.execution.document_pipeline import lambda_graph_loader, lambda_ocr
from adapters.execution.document_queue import DynamoModelCalls, SqsDocumentQueue
from adapters.execution.lambdas import start
from adapters.execution.office_renderer import lambda_renderer
from adapters.execution.ontop_engine import ontop_engine
from adapters.execution.project_deletion import graph_counter, graph_dropper
from adapters.execution.question_starters import LambdaQuestionStarter, graph_loader
from adapters.execution.source_catalog import connect
from adapters.execution.translation import document_translation_starter, translation_starter
from adapters.models.analysis import interpret_with_bedrock, read_references_with_bedrock
from adapters.models.document_embeddings import DocumentEmbeddings
from adapters.models.document_pipeline import (
    document_client,
    overview_with_bedrock,
)
from adapters.models.transcribe import AwsTranscriber
from adapters.models.translation import translate_with_bedrock
from adapters.persistence.agent_store import DynamoTurnReader
from adapters.persistence.analysis_progress import DynamoProgressRepository
from adapters.persistence.analysis_store import DynamoAnalysisRepository
from adapters.persistence.artifacts import S3ArtifactStore
from adapters.persistence.change_store import DynamoChangeRepository
from adapters.persistence.csv_import import DynamoUploadRepository
from adapters.persistence.document_collections import (
    DynamoCollectionReader,
    DynamoCollectionRepository,
)
from adapters.persistence.document_store import (
    DynamoDocumentRepository,
    S3CollectionFiles,
    S3DocumentFiles,
)
from adapters.persistence.expansion_store import DynamoExpansionRepository
from adapters.persistence.full_result_files import S3FullResultFiles
from adapters.persistence.identifier_store import DynamoIdentifierRepository
from adapters.persistence.import_spend import DynamoImportSpend
from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
from adapters.persistence.project_deletion import DynamoRecords, S3Prefixes, SharedQueryResults
from adapters.persistence.publication_jobs import DynamoPublicationJobs
from adapters.persistence.question_store import DynamoQuestionRepository
from adapters.persistence.realtime_notice import DynamoNotice
from adapters.persistence.repository import DynamoProjectRepository
from adapters.persistence.search_backends import backend as search_backend
from adapters.persistence.search_backends import marker, search_index
from adapters.persistence.source_context_store import DynamoContextRepository
from adapters.persistence.source_store import DynamoSourceRepository
from adapters.warehouse import athena_glue as glue_access
from adapters.warehouse.analysis import (
    capped_query,
    in_time,
    profile_source_table,
    scoped_query,
    source_query,
)
from adapters.warehouse.athena import run_query
from adapters.warehouse.csv_warehouse import AwsCsvWarehouse
from adapters.warehouse.project_deletion import athena_executions, glue_dropper, glue_existence
from adapters.warehouse.source_catalog import BotoAthenaGlueConnector
from application import process_memory
from application.analysis.analysis import Pipeline
from application.analysis.republish import Republish
from application.documents.collection_store import VisibleDocuments
from application.documents.collections import Collections
from application.documents.document_pipeline import DocumentPipeline
from application.documents.document_queue import QueueJob, QueueTurns
from application.documents.document_search import DocumentSearch
from application.documents.document_translation import ROUNDS as DOCUMENT_TRANSLATION_ROUNDS
from application.documents.document_translation import DocumentTranslation
from application.documents.documents_before_tables import ROUNDS as DOCUMENTS_BEFORE_TABLES_ROUNDS
from application.documents.documents_before_tables import DocumentsBeforeTables
from application.documents.documents_gone import DocumentsGone
from application.documents.field_dictionaries import backfill_after_promotion
from application.documents.statement_bearings import ROUNDS as BEARINGS_ROUNDS
from application.documents.web_sources import WebSources, tier_readings
from application.install_names import install_names
from application.knowledge.candidate_texts import CandidateTexts
from application.knowledge.column_types import ColumnTypes
from application.knowledge.display_texts import TextPreparer
from application.knowledge.document_definitions import unread_documents
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.impact_reading import held_message
from application.knowledge.knowledge_search import KnowledgeSearch
from application.knowledge.knowledge_store import (
    DecisionRefused,
    discard_version,
    load_snapshot,
    promote_version,
)
from application.knowledge.metric_readings import MetricReadings
from application.knowledge.review_lifecycle import attach_review_lifecycle
from application.knowledge.translation import TRANSLATE_ROUNDS, Translation, after_publish
from application.projects.csv_import import CsvImportPipeline
from application.projects.json_import import JsonPreparation
from application.projects.project_deletion import (
    Place,
    ProjectEraser,
    erase_once,
    project_places,
    redrive,
    split_s3,
)
from application.projects.repository import knowledge_languages, transcribes_media
from application.projects.source_access import target_for
from application.projects.source_context import ContextService
from application.projects.source_context_jobs import ContextJobs
from application.questions import ahead
from application.questions.comparison import compare_reports
from application.questions.evaluation import EvalCase, evaluate, metered_engine
from application.questions.evaluation import read_stored as read_stored_report
from application.questions.full_result import FullResults
from application.questions.local_time import LOCAL_ZONE, today_here
from application.questions.paths import sparql_path
from application.questions.probe import probe
from application.questions.question_runner import FINISH_TRIES, QuestionRunner
from application.questions.question_starters import comparing
from application.questions.question_store import (
    AnsweredScope,
    OntopRun,
    Question,
    QuestionChanged,
    update,
)
from application.questions.replay import ReplayCase, replay
from application.questions.scoped_sql import later_sql
from application.search.search_index import SearchIndex
from application.settings import get_settings
from core.analysis.athena import AthenaTarget, QueryFailed, QueryResult, ScanStopped
from core.knowledge.model import STORED
from core.knowledge.steward import MeasureInput
from core.query.evaluate import same_result
from core.query.firewall import EVERYTHING, guard_sql, source_columns
from core.query.notes import TRUNCATED
from core.query.spec import ROWS_SHOWN
from core.sources import athena_glue
from core.sources.athena_glue import AthenaGlueConfig
from core.stopping import Cancelled

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "_scope_probe": ("worker",),
    "_copy_manifest": ("worker",),
}


log = logging.getLogger(__name__)
logs.configure()


@cache
def _knowledge() -> DynamoKnowledgeRepository:
    settings = get_settings()
    knowledge = DynamoKnowledgeRepository(settings.table_name)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    attach_review_lifecycle(
        knowledge,
        artifacts,
        ExpansionRegistry(DynamoExpansionRepository(settings.table_name), artifacts),
        DynamoChangeRepository(settings.table_name),
        DynamoIdentifierRepository(settings.table_name),
    )
    return knowledge


@cache
def _expansion() -> ExpansionIntake | None:
    settings = get_settings()
    if settings.knowledge_review_mode == "legacy":
        return None
    return ExpansionIntake(
        ExpansionRegistry(
            DynamoExpansionRepository(settings.table_name),
            S3ArtifactStore(settings.artifact_bucket),
        ),
        settings.knowledge_review_mode,
        DynamoIdentifierRepository(settings.table_name),
        _knowledge(),
        texts=CandidateTexts(
            _text_preparer(),
            lambda project_id: knowledge_languages(
                DynamoProjectRepository(settings.table_name), project_id
            ),
        ),
    )


@cache
def _text_preparer() -> TextPreparer:
    """The knowledge's translator, for the words prepared where they are made: a document's
    analysis, a proposal registered (application.knowledge.display_texts). The analysis's
    model: customer words go to Claude alone (the stack's check)."""
    settings = get_settings()
    return TextPreparer(translate_with_bedrock(settings.llm_model_id), settings.llm_model_id)


@cache
def _analysis() -> Pipeline:
    settings = get_settings()
    return Pipeline(
        runs=DynamoAnalysisRepository(
            settings.table_name, S3ArtifactStore(settings.artifact_bucket)
        ),
        sources=DynamoSourceRepository(settings.table_name),
        artifacts=S3ArtifactStore(settings.artifact_bucket),
        profile_fn=profile_source_table,
        query_factory=source_query,
        interpret_fn=interpret_with_bedrock,
        references_fn=read_references_with_bedrock if settings.read_references else None,
        knowledge=_knowledge(),
        identifiers=DynamoIdentifierRepository(settings.table_name),
        expansion=_expansion(),
        readings=MetricReadings(DynamoExpansionRepository(settings.table_name)),
        semantics_budget_share=settings.semantics_budget_share,
        questions=DynamoQuestionRepository(
            settings.table_name,
            S3ArtifactStore(settings.artifact_bucket),
            membership_writes=settings.membership_writes,
            max_running=settings.max_running_questions,
        ),
        languages=lambda project_id: knowledge_languages(
            DynamoProjectRepository(settings.table_name), project_id
        ),
        translations=_start_translation,
        documents_before_tables=_documents_after_publish,
        document_field_backfill=_start_field_dictionaries,
        context_for_run=lambda run: _context().for_run(run),
        context_current=lambda run, revision: _context().current(run, revision),
        progress=DynamoProgressRepository(settings.table_name),
    )


def _republish() -> Republish:
    pipeline = _analysis()
    return Republish(
        DynamoPublicationJobs(get_settings().table_name),
        pipeline.runs,
        pipeline.sources,
        _knowledge(),
    )


def _republish_round(
    event: dict[str, Any],
    remaining_s: Callable[[], float],
) -> dict[str, Any]:
    return _republish().publish(event, _analysis(), remaining_s)


@cache
def _translation() -> Translation:
    settings = get_settings()
    return Translation(
        artifacts=S3ArtifactStore(settings.artifact_bucket),
        knowledge=_knowledge(),
        projects=DynamoProjectRepository(settings.table_name),
        # The analysis's model: customer words go to Claude alone (the stack's check).
        translate=translate_with_bedrock(settings.llm_model_id),
        model_id=settings.llm_model_id,
        load_graph=graph_loader(settings.graph_loader_function_name),
        changed=DynamoNotice(settings.table_name).knowledge,
    )


def _start_translation(project_id: str, round_: int = 0) -> None:
    """Continue on the analysis worker, including when an operator published the version."""
    function = get_settings().question_function_name or os.environ.get(
        "AWS_LAMBDA_FUNCTION_NAME", ""
    )
    translation_starter(function)(project_id, round_)


@cache
def _knowledge_lookup() -> KnowledgeSearch:
    """The knowledge index as a document's linking reads it (searching only)."""
    settings = get_settings()
    return KnowledgeSearch(
        S3ArtifactStore(settings.artifact_bucket),
        search_index(settings, search=True) or SearchIndex(),
        DocumentEmbeddings(settings.document_embedding_model, settings.document_embedding_region),
        settings.document_embedding_model,
        backend=search_backend(settings),
    )


def _start_linking(project_id: str, document_id: str) -> None:
    """A published document's linking, in the worker apart from its publish."""
    function = get_settings().question_function_name or os.environ.get(
        "AWS_LAMBDA_FUNCTION_NAME", ""
    )
    if function:
        start(
            function,
            {"action": "link_document", "project_id": project_id, "document_id": document_id},
        )


def _link_document(event: dict[str, Any]) -> dict[str, Any]:
    return _documents().link_entities(event["project_id"], event["document_id"])


def _start_registering(project_id: str, document_id: str, version: int) -> None:
    """The registration of a published document's definitions, in the worker apart from a
    publish that had no time left for it."""
    function = get_settings().question_function_name or os.environ.get(
        "AWS_LAMBDA_FUNCTION_NAME", ""
    )
    if function:
        start(
            function,
            {
                "action": "register_document",
                "project_id": project_id,
                "document_id": document_id,
                "version": version,
            },
        )


def _register_document(event: dict[str, Any], remaining: Callable[[], float]) -> dict[str, Any]:
    return _documents().register_document(
        event["project_id"], event["document_id"], int(event["version"]), remaining
    )


def _start_bearings(project_id: str, document_id: str, round_: int = 0) -> None:
    """Round `round_` (0: as the document's publish starts it) of the reading of what a
    published document's rules bear on, in the worker apart from its publish."""
    function = get_settings().question_function_name or os.environ.get(
        "AWS_LAMBDA_FUNCTION_NAME", ""
    )
    if function:
        start(
            function,
            {
                "action": "document_bearings",
                "project_id": project_id,
                "document_id": document_id,
                "round": round_,
            },
        )


def _document_bearings(event: dict[str, Any], remaining: Callable[[], float]) -> dict[str, Any]:
    """One round of it, the next started when time ran out with some left."""
    project_id, document_id = event["project_id"], event["document_id"]
    round_ = int(event.get("round", 0))
    done = _documents().bearings_round(project_id, document_id, remaining)
    if done.get("more") and round_ + 1 < BEARINGS_ROUNDS:
        _start_bearings(project_id, document_id, round_ + 1)
    return done


def _start_documents_before_tables(project_id: str, round_: int = 0, after: str = "") -> None:
    """Round `round_` (0: a new job) of the registration again of a project's documents
    analysed before any table's knowledge was published, in the worker apart from the
    publish that started it (application.documents.documents_before_tables)."""
    function = get_settings().question_function_name or os.environ.get(
        "AWS_LAMBDA_FUNCTION_NAME", ""
    )
    if function:
        start(
            function,
            {
                "action": "documents_before_tables",
                "project_id": project_id,
                "round": round_,
                **({"after": after} if after else {}),
            },
        )


def _start_field_dictionaries(project_id: str, after: str = "", document_id: str = "") -> None:
    function = get_settings().question_function_name or os.environ.get(
        "AWS_LAMBDA_FUNCTION_NAME", ""
    )
    if function:
        start(
            function,
            {
                "action": "document_field_dictionaries",
                "project_id": project_id,
                "after": after,
                "document_id": document_id,
            },
        )


def _field_dictionaries(event: dict[str, Any], remaining: Callable[[], float]) -> dict[str, Any]:
    from application.documents.field_dictionaries import backfill

    project = event["project_id"]
    after, document_id = str(event.get("after", "")), str(event.get("document_id", ""))
    result = backfill(_source_knowledge(), project, remaining, after=after, document_id=document_id)
    if result["more"] and result["after"] != after:
        _start_field_dictionaries(project, result["after"], document_id)
    return result


def _documents_after_publish(project_id: str) -> None:
    """A table analysis's version made active: the job started when a document of the
    project holds a definition kept unread, none invoked for nothing else."""
    intake = _expansion()
    if intake is not None and unread_documents(intake.registry.records, project_id):
        _start_documents_before_tables(project_id)


def _documents_before_tables(
    event: dict[str, Any], remaining: Callable[[], float]
) -> dict[str, Any]:
    """One round of it, the next started when time ran out with some left."""
    intake = _expansion()
    if intake is None:
        return {"skipped": "no registry"}
    project_id, round_ = event["project_id"], int(event.get("round", 0))
    done = DocumentsBeforeTables(intake.registry.records, _documents().register_again).run(
        project_id, remaining, after=str(event.get("after", ""))
    )
    if done.more and round_ + 1 < DOCUMENTS_BEFORE_TABLES_ROUNDS:
        _start_documents_before_tables(project_id, round_ + 1, done.last)
    return done.model_dump(mode="json")


@cache
def _document_translation() -> DocumentTranslation:
    settings = get_settings()
    return DocumentTranslation(
        documents=VisibleDocuments(
            DynamoDocumentRepository(settings.table_name),
            DynamoCollectionReader(settings.table_name),
        ),
        artifacts=S3ArtifactStore(settings.artifact_bucket),
        languages=lambda project_id: knowledge_languages(
            DynamoProjectRepository(settings.table_name), project_id
        ),
        prepare=lambda project_id, document_id: _documents().prepare_texts(project_id, document_id),
    )


def _translate_documents(event: dict[str, Any], remaining: Callable[[], float]) -> dict[str, Any]:
    """One round of the project's documents' missing words, the next started when time ran
    out with some left (application/documents/document_translation.py)."""
    project_id, round_ = event["project_id"], int(event.get("round", 0))
    every = bool(event.get("every"))
    record = _document_translation().run(
        project_id, round_, remaining, every=every, after=str(event.get("after", ""))
    )
    if record.more and round_ + 1 < DOCUMENT_TRANSLATION_ROUNDS:
        function = get_settings().question_function_name or os.environ.get(
            "AWS_LAMBDA_FUNCTION_NAME", ""
        )
        document_translation_starter(function)(
            project_id, round_ + 1, every=every, after=record.last
        )
    return record.model_dump(mode="json")


def _translate(event: dict[str, Any], remaining: Callable[[], float]) -> dict[str, Any]:
    """One round of the project's missing words in its other languages, published; the next
    started when time ran out with some left (application/knowledge/translation.py)."""
    project_id, round_ = event["project_id"], int(event.get("round", 0))
    record = _translation().run(project_id, round_, remaining)
    if record.more and round_ + 1 < TRANSLATE_ROUNDS:
        _start_translation(project_id, round_ + 1)
    return record.model_dump(mode="json")


@cache
def _csv_import() -> CsvImportPipeline:
    settings = get_settings()
    return CsvImportPipeline(
        sources=DynamoSourceRepository(settings.table_name),
        uploads=DynamoUploadRepository(settings.table_name),
        warehouse=AwsCsvWarehouse(
            settings.datalake_bucket,
            AthenaTarget(
                workgroup=settings.csv_workgroup, output_location=settings.csv_query_output
            ),
        ),
        artifacts=S3ArtifactStore(settings.artifact_bucket),
        runs=DynamoAnalysisRepository(
            settings.table_name, S3ArtifactStore(settings.artifact_bucket)
        ),
        default_budget_bytes=settings.analysis_budget_bytes,
        context_ready=lambda source: _context().capture_ready(source),
        context_pin=lambda run: _context().pin(run),
        # A re-import's new column types, published as a version of their own; its graph
        # loaded and its other languages' words started after it, as a person's change.
        column_types=ColumnTypes(
            _knowledge(),
            S3ArtifactStore(settings.artifact_bucket),
            after_publish(
                graph_loader(settings.graph_loader_function_name),
                _start_translation,
                lambda project_id: knowledge_languages(
                    DynamoProjectRepository(settings.table_name), project_id
                ),
            ),
        ),
    )


@cache
def _json_preparation() -> JsonPreparation:
    settings = get_settings()
    return JsonPreparation(
        uploads=DynamoUploadRepository(settings.table_name),
        warehouse=AwsCsvWarehouse(
            settings.datalake_bucket,
            AthenaTarget(
                workgroup=settings.csv_workgroup, output_location=settings.csv_query_output
            ),
        ),
        artifacts=S3ArtifactStore(settings.artifact_bucket),
        project_open=project_open,
        delete_manifest=S3Prefixes(settings.artifact_bucket).delete_prefix,
    )


@cache
def _document_search() -> DocumentSearch:
    """The worker writes the documents' search records and deletes them; it searches only
    to see that a version it wrote is found."""
    settings = get_settings()
    return DocumentSearch(
        DynamoDocumentRepository(settings.table_name),
        S3DocumentFiles(settings.document_bucket),
        DocumentEmbeddings(settings.document_embedding_model, settings.document_embedding_region),
        settings.document_embedding_model,
        search_index(settings, put=True, delete=True, visible=True) or SearchIndex(),
        indexed_as=marker(settings),
    )


@cache
def _queue() -> SqsDocumentQueue:
    settings = get_settings()
    return SqsDocumentQueue(
        settings.document_queue_url,
        settings.table_name,
        settings.document_queue_dispatcher_arn,
        settings.document_lanes,
    )


def _documents_gone() -> DocumentsGone:
    """What was read with a page that an import took away, read again without it: each document's
    in an invocation of its own, as after its publish."""
    store = _source_knowledge()
    shown = VisibleDocuments(store.documents, store.collections)
    return DocumentsGone(store.records, shown, _start_bearings)


@cache
def _collections() -> Collections:
    settings = get_settings()
    return Collections(
        DynamoCollectionRepository(settings.table_name),
        DynamoDocumentRepository(settings.table_name),
        S3CollectionFiles(settings.document_bucket),
        _knowledge(),
        S3ArtifactStore(settings.artifact_bucket),
        DynamoChangeRepository(settings.table_name),
        analysis_profile=settings.llm_model_id
        + (
            f":{settings.document_reextract_generation}"
            if settings.document_reextract_generation
            else ""
        ),
        expansion=_expansion(),
        source_knowledge=_source_knowledge(),
        queue=_queue(),
        drop_vectors=_document_search().forget,
        spend=DynamoImportSpend(settings.table_name),
        documents_gone=_documents_gone(),
    )


@cache
def _web_sources() -> WebSources:
    """Web sites as document sources: previewed, crawled in rounds (this function's
    internet access: no VPC), imported into their collection (_collections)."""
    from adapters.persistence.web_sources import DynamoWebSources
    from adapters.web.fetcher import check_public, site_fetcher

    settings = get_settings()
    return WebSources(
        DynamoWebSources(settings.table_name),
        S3DocumentFiles(settings.document_bucket),
        _collections(),
        lambda scope: site_fetcher(scope.origin, settings.web_source_per_second),
        check_url=check_public,
        tier_models=tier_readings(settings.llm_model_id, settings.document_tier_models),
        overview=overview_with_bedrock(settings.llm_model_id),
        language_of=lambda project_id: knowledge_languages(
            DynamoProjectRepository(settings.table_name), project_id
        )[0],
    )


def _web_fail(event: dict[str, Any]) -> dict[str, Any]:
    _web_sources().fail(event)
    return {"failed": True}


@cache
def _turns() -> QueueTurns:
    """A queued document's turn, begun and ended (the DocumentQueue state machine)."""
    settings = get_settings()
    return QueueTurns(
        DynamoDocumentRepository(settings.table_name),
        _queue().serve,
        record=_collections().record_document,
        collection_current=_collections().current_job,
        collection_budget=_collections().over_budget,
        reindex=_document_search().reindex,
        lanes=settings.document_lanes,
        calls=DynamoModelCalls(settings.table_name),
    )


def _queue_claim(event: dict[str, Any]) -> dict[str, Any]:
    return _turns().claim(QueueJob.model_validate(event["job"]), int(event.get("turns", 1)))


def _queue_done(event: dict[str, Any]) -> dict[str, Any]:
    return _turns().done(QueueJob.model_validate(event["job"]), event.get("claim") or {})


@cache
def _source_knowledge():
    from types import SimpleNamespace

    from adapters.persistence.project_graph_runtime import attach
    from application.documents.collection_store import VisibleDocuments
    from application.documents.source_knowledge import SourceKnowledgeStore

    settings = get_settings()
    store = SourceKnowledgeStore(
        DynamoExpansionRepository(settings.table_name),
        S3DocumentFiles(settings.document_bucket),
        DynamoDocumentRepository(settings.table_name),
        DynamoCollectionRepository(settings.table_name),
        _knowledge(),
    )
    state = SimpleNamespace(
        projects=DynamoProjectRepository(settings.table_name),
        expansion_records=store.records,
        documents=store.documents,
        document_collection_records=store.collections,
        source_knowledge=store,
        document_reads=VisibleDocuments(store.documents, store.collections),
        knowledge=store.knowledge,
        artifacts=S3ArtifactStore(settings.artifact_bucket),
        knowledge_changes=DynamoChangeRepository(settings.table_name),
        source_context_records=DynamoContextRepository(settings.table_name),
    )
    attach(SimpleNamespace(state=state), settings)
    return store


@cache
def _documents() -> DocumentPipeline:
    settings = get_settings()
    return DocumentPipeline(
        documents=DynamoDocumentRepository(settings.table_name),
        files=S3DocumentFiles(settings.document_bucket),
        artifacts=S3ArtifactStore(settings.artifact_bucket),
        knowledge=_knowledge(),
        expansion=_expansion(),
        source_knowledge=_source_knowledge(),
        model_id=settings.llm_model_id,
        tier_models=settings.document_tier_models,
        about_model=settings.document_about_model,
        document_calculations=settings.document_calculations,
        document_bearings=settings.document_bearings,
        knowledge_lookup=lambda snapshot, text, kinds: _knowledge_lookup().lookup(
            snapshot, text, kinds, size=8
        ),
        start_linking=_start_linking,
        start_bearings=_start_bearings,
        start_registering=_start_registering,
        spend=DynamoImportSpend(settings.table_name),
        summary_invoke=overview_with_bedrock(settings.llm_model_id),
        render_office=lambda_renderer(
            settings.document_renderer_function_name, S3DocumentFiles(settings.document_bucket)
        ),
        transcriber=AwsTranscriber(settings.document_bucket),
        transcribe_media=lambda project_id: transcribes_media(
            DynamoProjectRepository(settings.table_name), project_id
        ),
        index_document=_document_search().index,
        retire_index=_document_search().retire,
        promote_index=_document_search().promote,
        graph_loader=lambda_graph_loader(settings.graph_loader_function_name),
        sources=DynamoSourceRepository(settings.table_name),
        ocr_fn=lambda_ocr(settings.ocr_function_name),
        query_factory=source_query,
        model_client=document_client,
        languages=lambda project_id: knowledge_languages(
            DynamoProjectRepository(settings.table_name), project_id
        ),
        texts=_text_preparer(),
        material_purpose=lambda project, document: _context().records.purpose(project, document),
        calls=DynamoModelCalls(settings.table_name),
    )


@cache
def _context() -> ContextService:
    settings = get_settings()
    return ContextService(
        records=DynamoContextRepository(settings.table_name),
        documents=DynamoDocumentRepository(settings.table_name),
        files=S3DocumentFiles(settings.document_bucket),
        artifacts=S3ArtifactStore(settings.artifact_bucket),
        sources=DynamoSourceRepository(settings.table_name),
        knowledge=_knowledge(),
        project_open=project_open,
    )


def _context_prepare(event: dict[str, Any]) -> dict[str, Any]:
    return _context().prepare(event["project_id"], event["draft_id"], event["attempt"])


def _context_apply(event: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    service = _context()
    draft = service.get(event["project_id"], event["draft_id"])
    if draft.attempt != event["attempt"]:
        return {"done": True, "analysis": None}
    return ContextJobs(
        service,
        DynamoAnalysisRepository(settings.table_name, S3ArtifactStore(settings.artifact_bucket)),
        settings.analysis_budget_bytes,
    ).apply(event["project_id"], event["draft_id"], event["revision"])


def _context_fail(event: dict[str, Any]) -> dict[str, Any]:
    _context().fail_job(event["project_id"], event["draft_id"], event["attempt"])
    return {"done": True}


def _part_starter(configured: str) -> Callable[[Question], None] | None:
    """This worker invoking itself for a part: its name as configured, else its own."""
    name = configured or os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "")
    return LambdaQuestionStarter(name).start if name else None


@cache
def _questions() -> QuestionRunner:
    settings = get_settings()
    # The SQL runs here: the worker's role is the one customer accounts trust.
    return deployed_runner(
        settings,
        query_factory=capped_query(settings.question_scan_limit_bytes),
        scoped_query=(
            scoped_query(settings.question_scan_limit_bytes) if settings.scope_engine else None
        ),
        # A part of a split question is a run of this worker of its own (its own time), the
        # first ones answered in the question's where the deployment says so.
        start_part=_part_starter(settings.question_function_name),
        parts_here=settings.parts_here,
        project_open=project_open,
        request_index=_index_requester(settings.question_function_name),
    )


@cache
def _chat_turns() -> DynamoTurnReader:
    """The chat turns whose first question this worker begins (application.questions.ahead)."""
    return DynamoTurnReader(get_settings().table_name)


def _index_requester(configured: str) -> Callable[[str], None] | None:
    """The analysis worker (this one, or the one a question worker names) asked to bring
    a project's knowledge index to its active version, in a run of its own."""
    name = configured or os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "")
    if not name:
        return None
    return lambda project_id: start(name, {"action": "knowledge_index", "project_id": project_id})


@cache
def _knowledge_search() -> KnowledgeSearch:
    """The worker writes the knowledge index (and searches it to see a write is found)."""
    settings = get_settings()
    return KnowledgeSearch(
        S3ArtifactStore(settings.artifact_bucket),
        search_index(settings, put=True, delete=True, visible=True) or SearchIndex(),
        DocumentEmbeddings(settings.document_embedding_model, settings.document_embedding_region),
        settings.document_embedding_model,
        backend=search_backend(settings),
    )


def _knowledge_index(event: dict[str, Any]) -> dict[str, Any]:
    """The project's knowledge index brought to its active version: what changed embedded
    and put, what went deleted (knowledge_search.KnowledgeSearch.index)."""
    settings = get_settings()
    if not (settings.knowledge_search and search_backend(settings)):
        return {"skipped": "knowledge_search.off"}
    project_id = str(event["project_id"])
    active = _knowledge().active(project_id)
    if active is None:
        return {"skipped": "no active knowledge"}
    search = _knowledge_search()
    if search.standing(project_id) == (active.version, False):
        return {"skipped": "indexed", "version": active.version}
    snapshot = load_snapshot(search.artifacts, active)
    return {"version": active.version, **search.index(snapshot)}


def _cases() -> tuple[Any, Any]:
    """The confirmed cases and their records in the knowledge index (verified_examples)."""
    from adapters.persistence.verified_store import DynamoVerifiedRepository
    from application.questions.verified_examples import ExampleIndex

    search = _knowledge_search()
    return (
        DynamoVerifiedRepository(get_settings().table_name),
        ExampleIndex(search.index_records, search.embed),
    )


def _verified_prepare(event: dict[str, Any]) -> dict[str, Any]:
    """A confirmed case's words in the project's languages, its records put
    (verified_examples.prepare_case): started when an editor confirms an answer."""
    from application.questions.verified_examples import prepare_case
    from core.query.definitions_read import field_sources

    settings = get_settings()
    if not (settings.knowledge_search and search_backend(settings)):
        return {"skipped": "knowledge_search.off"}
    project_id = str(event["project_id"])
    active = _knowledge().active(project_id)
    if active is None:
        return {"skipped": "no active knowledge"}
    cases, index = _cases()
    return prepare_case(
        cases,
        index,
        project_id,
        str(event["verified_id"]),
        load_snapshot(_knowledge_search().artifacts, active),
        knowledge_languages(DynamoProjectRepository(settings.table_name), project_id),
        # The analysis's model: customer words go to Claude alone (the stack's check).
        translate_with_bedrock(settings.llm_model_id),
        current_fields=lambda user: field_sources(_questions().snapshot(project_id, user)),
    )


def _forget_cases(project_id: str) -> int:
    """Every record of the project's confirmed cases, with its knowledge's (erased)."""
    from application.questions.verified_examples import forget_cases

    cases, index = _cases()
    return forget_cases(cases, index, project_id)


def _runner_at(project_id: str, version: int | None) -> QuestionRunner:
    """The question runner over knowledge `version`; None, or the active one: as users'
    questions are answered. Another is read only: nothing it answers is kept as a
    question, and no knowledge is written."""
    runner = _questions()
    active = runner.knowledge.active(project_id)
    if version is None or (active is not None and active.version == version):
        return runner
    return runner.at(int(version))


# How the first-screen agent answers an evaluation's cases where this worker can run it
# (the evaluation worker's own bundle: knoria_evaluation_worker): None here, whose bundle
# leaves the agent's MCP stack out. A run recorded on the agent's path then fails.
_AGENT: Any = None


def answer_with_agent(agent: Any) -> None:
    """`agent` answers the agent-path runs this worker evaluates (knoria_api
    evaluation_agent.EvaluationAgent: enabled(project, user), and the answers)."""
    global _AGENT
    _AGENT = agent


def _evaluate_registered(
    event: dict[str, Any], remaining_s: Callable[[], float] = lambda: math.inf
) -> dict[str, Any]:
    """A project editor's stored run, reauthorized before customer data is read."""
    from dataclasses import replace

    from adapters.execution.evaluations import evaluation_starter, execution_config
    from adapters.models.evaluation import evaluation_client, grader
    from adapters.persistence.evaluation_store import DynamoEvaluationRepository
    from application.knowledge.evaluation_runner import AnswerPath, execute
    from application.projects.access import Role, require_whole_data

    settings = get_settings()
    runner = replace(_questions(), model_client=evaluation_client)
    store = DynamoEvaluationRepository(settings.table_name, runner.artifacts)
    project_id, run_id = event["project_id"], event["run_id"]
    run = store.get_run(project_id, run_id)
    if run is None:
        raise LookupError("평가 실행을 찾을 수 없습니다.")
    if run.status != "queued":
        return {"run_id": run_id}
    # How the deployment answers the project now: a run recorded on the other path (or on
    # the agent's, here without one) is not answered on this one.
    path: AnswerPath = (
        "agent" if _AGENT is not None and _AGENT.enabled(project_id, run.requested_by) else "engine"
    )
    if run.fingerprint != execution_config(runner, settings, path, run.prompt_set, run.ablate)[0]:
        message = "평가 도중 코드나 실행 설정이 변경되었습니다. 현재 조건에서 새 평가를 시작하세요."
        store.fail_queued(project_id, run_id, message)
        return {"failed": message}
    if run.judge_model_id and run.judge_model_id not in runner.choices:
        message = "평가 모델 설정이 변경되었습니다. 현재 설정을 확인한 뒤 다시 평가하세요."
        store.fail_queued(project_id, run_id, message)
        return {"failed": message}
    try:
        require_whole_data(
            DynamoProjectRepository(settings.table_name), project_id, run.requested_by, Role.EDITOR
        )
    except Exception:
        message = "평가를 요청한 사용자의 프로젝트 권한을 확인하지 못했습니다."
        store.fail_queued(project_id, run_id, message)
        return {"failed": message}
    from adapters.persistence.prompt_sets import install
    from core import prompts

    install()
    try:
        # The run's prompts, a candidate's set too, for this invocation only.
        prompts.use(run.prompt_set or None)
        execute(
            store,
            runner,
            project_id,
            run_id,
            grader(runner.model_client, run.judge_model_id or run.model_id),
            evaluation_starter(
                settings.evaluation_function_name or os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "")
            )
            if settings.evaluation_function_name or os.environ.get("AWS_LAMBDA_FUNCTION_NAME")
            else None,
            remaining_s=remaining_s,
            agent=_AGENT if path == "agent" else None,
            diagnostic_cleanup=S3Prefixes(settings.artifact_bucket).delete_prefix,
        )
    finally:
        # Nothing of this invocation's run is kept by the warm container for the next.
        prompts.use(None)
        if path == "agent" and hasattr(_AGENT, "release"):
            _AGENT.release()
        process_memory.release()
    return {"run_id": run_id}


def _evaluate(event: dict[str, Any]) -> dict[str, Any]:
    """Operators only (scripts/knoria_ops.py evaluate); the report is also kept in S3.

    `version`: the knowledge to evaluate (default: the active one), a candidate before it
    is promoted. Ontop serves the mapping of the version asked for, a candidate's too.
    `split`: whether compound questions are split in parts for this run (default: the
    deployed setting). `model_id`: the model it is asked with, one of the choices
    (default: the deployment's); the report says which."""
    project_id = event["project_id"]
    cases = [EvalCase.model_validate(c) for c in event["cases"]]
    settings = get_settings()
    engine = event.get("engine")
    if engine:
        from core.query.engines import ENGINES

        # Who writes the spec for this run alone (an engine measured before it is made the
        # deployment's): one the deployment could run, the membership writer only where
        # its writes are on, as Settings holds the deployment's own.
        if engine not in ENGINES:
            raise ValueError(f"engine {engine!r} is not one of {sorted(ENGINES)}")
        if engine == "llm_membership" and not settings.membership_writes:
            raise ValueError("llm_membership requires KNORIA_MEMBERSHIP_WRITES=1")
    runner = _runner_at(project_id, event.get("version"))
    if engine:
        runner = replace(runner, spec_engine=engine)
    if event.get("split") is not None:
        # The operator's for this run alone (a flag change measured before it is made): a
        # copy, the runner the worker keeps for users' questions as it is.
        runner = replace(runner, split_questions=bool(event["split"]))
    if event.get("model_id"):
        if event["model_id"] not in runner.choices:
            # An operator's typo is said, not measured as the default.
            raise ValueError(f"model {event['model_id']!r} is not one of {runner.choices}")
        runner = runner.with_model(event["model_id"])
    # One day for the run, every path's (the operator's `today`, else the run's first day
    # where the users are): two runs asked on different days are not compared as alike.
    day = date.fromisoformat(event["today"]) if event.get("today") else today_here()

    def later_at(asked: date) -> dict[str, Any]:
        """The later paths as a case of `asked` is asked them (its `as_of`, its today)."""
        paths: dict[str, Any] = {}
        if runner.translate is not None:
            paths["ontop"] = metered_engine(
                lambda billed: ontop_engine(
                    runner, project_id, settings.ontop_function_name, today=asked, billed=billed
                )
            )
        paths["direct"] = metered_engine(
            lambda billed: next(
                p.run
                for p in runner.later(project_id, EVERYTHING, today=asked, billed=billed)
                if p.engine == "direct"
            )
        )
        return paths

    report = evaluate(
        runner, project_id, cases, today=day, later_at=later_at, commit=settings.commit
    )
    # Named by the version too: an operator evaluates the active one and a candidate.
    key = (
        f"projects/{project_id}/evaluations/"
        f"{report.started_at:%Y%m%dT%H%M%S}-v{report.knowledge_version:04d}.json"
    )
    runner.artifacts.put_json(key, report.model_dump_json())
    return {
        "key": key,
        "matched": report.matched,
        "ontop_matched": report.ontop_matched if runner.translate is not None else None,
        "direct_matched": report.direct_matched,
        "cascade_matched": report.cascade_matched,
        "matched_v2": report.matched_v2,
        "ontop_matched_v2": report.ontop_matched_v2 if runner.translate is not None else None,
        "direct_matched_v2": report.direct_matched_v2,
        "cascade_matched_v2": report.cascade_matched_v2,
        "cascade_v2": report.cascade_v2,
        "flipped_v2": report.flipped_v2,
        "by_path": report.by_path,
        "scored": report.scored,
        # Asked back where the case allows it (right, apart from answers), and asked back
        # in a report kept before the options were stored (likely right, not checked).
        "today": report.today.isoformat() if report.today else None,
        "clarify_matched": report.clarify_matched,
        "answered_after_pick": report.answered_after_pick,
        "clarify_unverified": report.clarify_unverified,
        # Split where the gold is one question: wrong, counted apart.
        "false_splits": report.false_splits,
        "gold_reruns": report.gold_reruns,
        "gold_by": report.gold_by,
        "scanned_bytes": report.scanned_bytes,
        **report.model_dump(mode="json"),
    }


@cache
def _eraser() -> ProjectEraser:
    settings = get_settings()
    places = project_places(
        settings.artifact_bucket,
        settings.document_bucket,
        settings.datalake_bucket,
        settings.csv_query_output,
    )
    lake = S3Prefixes(settings.datalake_bucket)
    return ProjectEraser(
        sources=DynamoSourceRepository(settings.table_name),
        documents=DynamoDocumentRepository(settings.table_name),
        records=DynamoRecords(settings.table_name),
        files=[(S3Prefixes(p.bucket), p.parent) for p in places],
        drop_database=glue_dropper(),
        lake_sources=lambda p: lake.children(f"csv/{p}/"),
        shared_results=SharedQueryResults(
            Place(*split_s3(settings.csv_query_output)),
            settings.datalake_bucket,
            lambda: athena_executions(settings.csv_workgroup),
        )
        if settings.csv_query_output
        else None,
        drop_vectors=lambda documents: sum(_document_search().forget(d) for d in documents),
        drop_knowledge_records=lambda project: (
            _knowledge_search().forget(project) + _forget_cases(project)
            if search_backend(get_settings())
            else 0
        ),
        drop_graphs=(
            graph_dropper(settings.graph_loader_function_name)
            if settings.graph_loader_function_name
            else None
        ),
        glue_exists=glue_existence(),
        count_graphs=(
            graph_counter(settings.graph_loader_function_name)
            if settings.graph_loader_function_name
            else None
        ),
    )


def _redrive_erasures(
    event: dict[str, Any], remaining_s: Callable[[], float] = lambda: math.inf
) -> dict[str, Any]:
    """The schedule's sweep of projects left deleting (project_deletion.redrive), within
    this invocation's own time."""
    lines = redrive(
        _eraser(),
        mode=get_settings().erase_redrive,
        now=datetime.now(UTC),
        remaining_s=remaining_s,
    )
    return {"redriven": lines}


def _delete_project(event: dict[str, Any]) -> dict[str, Any]:
    """A project its owner deleted: erased everywhere, every version of every file.
    Safe to run again if it stops; an active project is refused."""
    return {"erased": erase_once(_eraser(), event["project_id"])}


def _measure(event: dict[str, Any]) -> dict[str, Any]:
    """A measurement the steward asked for, run where the customer's data is reachable."""
    check = _questions().measure(
        event["project_id"], event["user"], MeasureInput.model_validate(event["request"])
    )
    return check.model_dump(mode="json")


def _compare(event: dict[str, Any]) -> dict[str, Any]:
    """Answer a question through Ontop too, and say whether it agrees with the answer.

    Over what its person may see, as the answer itself was: their knowledge, their scope.
    """
    runner = _questions()
    question = runner.questions.get(event["project_id"], event["question_id"])
    if question is None or question.ontop is None or question.ontop.status != "running":
        # Delivered again (an async invoke is at least once), or read past its deadline
        # after waiting in Lambda's queue: compared once, or not at all.
        return {"status": question.ontop.status if question and question.ontop else "missing"}
    # Its deadline counts from now (deadlines.py): read within it, it is not past.
    begun = question.ontop.model_copy(update={"started_at": datetime.now(UTC)})
    started = update(
        runner.questions,
        question.project_id,
        question.id,
        lambda q: q.model_copy(update={"ontop": begun}) if comparing(q) else None,
    )
    if started is None:
        return {"status": "skipped"}
    question = started
    started = time.monotonic()
    # The scope it is asked within, kept with it: what it says is shown again only while
    # its reader's scope covers this one (answer_scope). None: refused before it was read.
    within: AnsweredScope | None = None
    try:
        if runner.translate is None:
            raise LookupError("Ontop이 배포되지 않았습니다.")
        scope = runner.scopes(question.project_id, question.asked_by)
        within = AnsweredScope.of(scope)
        snapshot = runner.snapshot(question.project_id, question.asked_by)
        engine = sparql_path(
            project_id=question.project_id,
            client=runner.model_client(),
            model_id=runner.model_id,
            today=datetime.now(LOCAL_ZONE).date(),
            translate=runner.translate,
            run_sql=runner.later_runner(question.project_id, scope),
        )
        got = engine(question.question, snapshot)
        answer = question.answer
        # Read as the answer paths read: to one row beyond those shown.
        truncated = len(got.rows) > ROWS_SHOWN
        cut = answer is not None and any(n.code in TRUNCATED for n in answer.notes)
        found = QueryResult(got.columns, got.rows, 0) if got.status == "answered" else None
        # Either side cut: the rows shown are not the result, and are not compared.
        same = (
            same_result(found, QueryResult(answer.columns, answer.rows, 0))
            if found is not None and answer is not None and not truncated and not cut
            else None
        )
        run = OntopRun(
            status=got.status,
            sparql=got.source,
            sql=later_sql(got.sql) if got.sql else "",
            columns=got.columns,
            column_types=got.column_types,
            column_schema=got.column_schema,
            rows=got.rows[:ROWS_SHOWN],
            message=got.message or " ".join(n if isinstance(n, str) else n.text for n in got.notes),
            same_as_answer=same,
            truncated=truncated,
        )
    except Exception as error:
        log.exception("_compare failed")
        run = OntopRun(status="failed", message=f"{type(error).__name__}: {error}"[:500])
    run.elapsed_ms = int((time.monotonic() - started) * 1000)
    run.started_at = begun.started_at
    run.compared_within = within
    # The comparison's field alone, over the question as it is now (its answer is not
    # this step's to write), read again as often as an answer's is.
    try:
        update(
            runner.questions,
            question.project_id,
            question.id,
            lambda q: q.model_copy(update={"ontop": run}),
            tries=FINISH_TRIES,
        )
    except QuestionChanged:
        log.error("question.compare_lost question=%s", question.id)
        return {"status": "lost"}
    return {"status": run.status}


def _full_result(event: dict[str, Any]) -> dict[str, Any]:
    """The file of every row of an answer the screen cut (application.questions.full_result),
    each row written as the engine's result is read: none of them is held."""
    settings = get_settings()
    limit = settings.question_scan_limit_bytes
    return FullResults(
        _questions(),
        S3FullResultFiles(settings.artifact_bucket),
        lambda rows: (capped_query(limit, rows), scoped_query(limit, rows)),
    ).run(event)


def _probe(event: dict[str, Any]) -> dict[str, Any]:
    """Operators only (scripts/knoria_ops.py probe): the report is also kept in S3.
    `version`: as for `evaluate`."""
    project_id = event["project_id"]
    runner = _runner_at(project_id, event.get("version"))
    report = probe(runner, project_id, questions=event.get("questions"))
    key = (
        f"projects/{project_id}/probes/"
        f"{report.started_at:%Y%m%dT%H%M%S}-v{report.knowledge_version:04d}.json"
    )
    runner.artifacts.put_json(key, report.model_dump_json())
    return {
        "key": key,
        "held": report.held,
        "asked": report.asked,
        **report.model_dump(mode="json"),
    }


def _replay(event: dict[str, Any]) -> dict[str, Any]:
    """Operators only (scripts/knoria_ops.py replay): the specs a report kept, compiled by
    this release over knowledge `version` (default: the active one) and run, each within
    the question scan limit. The report is also kept in S3."""
    project_id = event["project_id"]
    runner = _runner_at(project_id, event.get("version"))
    cases = [ReplayCase.model_validate(c, context=STORED) for c in event["cases"]]
    report = replay(runner, project_id, cases, replayed=event.get("replayed", ""))
    key = (
        f"projects/{project_id}/replays/"
        f"{report.started_at:%Y%m%dT%H%M%S}-v{report.knowledge_version:04d}.json"
    )
    runner.artifacts.put_json(key, report.model_dump_json())
    return {
        "key": key,
        "same_spec_different_result": report.same_spec_different_result,
        "regressions": report.regressions,
        "unpinned_cases": report.unpinned_cases,
        "scanned_bytes": report.scanned_bytes,
        **report.model_dump(mode="json"),
    }


def _promote_version(event: dict[str, Any]) -> dict[str, Any]:
    """Operators only (scripts/knoria_ops.py promote): make a version active, recorded,
    and load its graph. Promoting the version it replaced rolls it back."""
    runner = _questions()
    project_id = event["project_id"]
    evaluations = list(event.get("evaluations") or [])
    comparison = None
    if event.get("compare"):
        # [the active version's report, the candidate's]: scored under one condition.
        active_key, candidate_key = event["compare"]
        stored = [
            read_stored_report(runner.artifacts.get_json(k)) for k in (active_key, candidate_key)
        ]
        try:
            comparison = compare_reports(
                *stored,
                active_key=active_key,
                candidate_key=candidate_key,
                other_days=bool(event.get("other_days")),
                other_builds=bool(event.get("other_builds")),
            ).model_dump(mode="json")
        except ValueError as error:  # another project, or days the operator did not say
            return {"refused": str(error)}
        evaluations = [*dict.fromkeys([*evaluations, candidate_key])]
    if not event.get("force") and not event.get("meant"):
        found = _held_by_candidate(runner, project_id, int(event["version"]))
        if found:
            return {"refused": held_message(found)}
    try:
        promoted = promote_version(
            runner.artifacts,
            runner.knowledge,
            project_id,
            int(event["version"]),
            by=event.get("by") or "ops",
            reason=event.get("reason") or "",
            evaluations=evaluations,
            force=bool(event.get("force")),
            comparison=comparison,
        )
    except DecisionRefused as error:
        return {"refused": str(error)}
    graph_loader(get_settings().graph_loader_function_name)(project_id, promoted.version)
    backfill_after_promotion(runner.artifacts, promoted, _start_field_dictionaries)
    # A candidate holds the forms of the version it was made from: what it adds is written.
    _start_translation(project_id)
    return {"version": promoted.version, **promoted.decisions[-1].model_dump(mode="json")}


def _evaluation_store(runner: QuestionRunner) -> Any:
    """The project's reference cases and evaluation runs."""
    from adapters.persistence.evaluation_store import DynamoEvaluationRepository

    return DynamoEvaluationRepository(get_settings().table_name, runner.artifacts)


def _held_by_candidate(runner: QuestionRunner, project_id: str, number: int) -> list[Any]:
    """The held answers a candidate would break or change, read as the screen reads them
    (impact_reading.held_back); none for a version that is not a candidate (going back
    to one is a rollback, not a review)."""
    from application.knowledge.impact_reading import (
        asked_questions,
        held_back,
        referenced_questions,
    )

    candidate = runner.knowledge.get(project_id, number)
    active = runner.knowledge.active(project_id)
    if candidate is None or candidate.status != "candidate" or active is None:
        return []
    store = _evaluation_store(runner)
    asked = asked_questions(
        runner.questions, project_id, referenced_questions(store.cases(project_id))
    )
    return held_back(
        load_snapshot(runner.artifacts, active),
        load_snapshot(runner.artifacts, candidate),
        asked,
        lambda snapshot: runner.sql_runner(project_id, snapshot),
    )


def _discard_version(event: dict[str, Any]) -> dict[str, Any]:
    """Operators only (scripts/knoria_ops.py discard): a candidate marked discarded,
    recorded; its files are kept."""
    runner = _questions()
    try:
        discarded = discard_version(
            runner.knowledge,
            event["project_id"],
            int(event["version"]),
            by=event.get("by") or "ops",
            reason=event.get("reason") or "",
            evaluations=list(event.get("evaluations") or []),
            measurement_defect=bool(event.get("measurement_defect")),
        )
    except DecisionRefused as error:
        return {"refused": str(error)}
    return {"version": discarded.version, **discarded.decisions[-1].model_dump(mode="json")}


def _athena_glue(event: dict[str, Any]) -> dict[str, Any]:
    """A connection test or a catalog capture the API asked for: only the worker's role
    reaches customer accounts."""
    return connect(BotoAthenaGlueConnector(get_settings().trusted_roles), event)


def _scope_probe(event: dict[str, Any]) -> dict[str, Any]:
    """Operators only: whether the engine holds a scope on this source. A session held to
    `inside` alone, by the policy a scoped person's questions are held to (its kind's:
    the customer's role, or our copy reader), reads one row of it; with `partition`
    ({key: value}), one row of that partition too, named by its values (Athena reads it
    by glue:GetPartition, not GetPartitions); and is asked one of `outside`: what AWS
    took of the policy, and whether each read ran or was refused, by its code. Read only;
    nothing is kept."""
    from application.projects.source_store import WarehouseCopyConfig, load_catalog
    from core.analysis.profile import PartitionPin, partition_filter

    runner = _questions()
    source = runner.sources.get(event["project_id"], event["source_id"])
    if source is None or source.capture is None:
        return {"failed": "a captured source is needed"}
    if isinstance(source.config, AthenaGlueConfig):
        region = source.config.region
        if source.config.account_mode == "current":
            from application.projects.current_account import reader_role

            request = {"RoleArn": reader_role(source.config, source.project_id, get_settings())}
        else:
            request = {
                "RoleArn": source.config.role_arn,
                "ExternalId": athena_glue.external_id(source.project_id),
            }
    elif isinstance(source.config, WarehouseCopyConfig):
        region = os.environ.get("AWS_REGION", "ap-northeast-2")
        request = {"RoleArn": get_settings().copy_scoped_reader_role_arn}
    else:
        return {"failed": "a warehouse source or a copied one is needed"}
    policy = runner.policy_for(source, {event["inside"]})
    if policy is None:
        return {"failed": "the engine holds no scope on this source"}
    said: dict[str, Any] = {"policy_chars": len(policy)}
    request |= {
        "RoleSessionName": (athena_glue.SESSION_PREFIX + source.project_id)[:64],
        "DurationSeconds": 900,
        "Policy": policy,
    }
    assumed = boto3.client("sts", region_name=region).assume_role(**request)
    said["packed_percent"] = assumed.get("PackedPolicySize")
    credentials = assumed["Credentials"]
    session = boto3.Session(
        aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"],
        aws_session_token=credentials["SessionToken"],
        region_name=region,
    )
    target = target_for(source, get_settings())
    sqls = {side: f"SELECT 1 FROM {_quoted(event[side])} LIMIT 1" for side in ("inside", "outside")}
    if event.get("partition"):
        table = next(
            t
            for t in load_catalog(runner.artifacts, source.capture.catalog_key).tables
            if f"{t.database}.{t.name}" == event["inside"]
        )
        pin = PartitionPin(values=event["partition"], partition_count=1, first={}, last={})
        where = partition_filter(table, pin)
        sqls["inside_partition"] = f"SELECT 1 FROM {_quoted(event['inside'])}{where} LIMIT 1"
    for side, sql in sqls.items():
        try:
            run_query(session, target, sql, max_rows=1)
            said[side] = "read"
        except QueryFailed as error:
            said[side] = f"refused: {str(error)[:200]}"
    log.info("scope.probe %s", json.dumps(said))
    return said


def _quoted(name: str) -> str:
    database, table = name.split(".", 1)
    return f'"{database}"."{table}"'


def _source_inventory(event: dict[str, Any]) -> dict[str, Any]:
    """Operators only (scripts/knoria_ops.py inventory): what a source's tables hold in S3,
    counted with the session its analysis reads with (analysis/inventory.py): objects and
    bytes per table and partition, the encryption, the region. No object is read."""
    from adapters.warehouse.inventory import inventory
    from adapters.warehouse.profile import glue_partitions
    from adapters.warehouse.source_access import session_for
    from application.projects.source_store import load_catalog

    runner = _questions()
    source = runner.sources.get(event["project_id"], event["source_id"])
    if source is None or source.capture is None:
        return {"failed": f"소스 {event['source_id']}의 카탈로그가 없습니다."}
    session = session_for(source)
    catalog = load_catalog(runner.artifacts, source.capture.catalog_key)
    tables = [
        inventory(session, t, glue_partitions(session, t) if t.partition_keys else [])
        for t in catalog.tables
    ]
    return {"tables": [t.model_dump(mode="json") for t in tables]}


def _source_probe_inventory(event: dict[str, Any]) -> dict[str, Any]:
    from adapters.warehouse.probe_inventory import current_probe_inventory
    from adapters.warehouse.source_access import session_for
    from application.projects.source_store import load_catalog

    runner = _questions()
    source = runner.sources.get(event["project_id"], event["source_id"])
    if source is None or source.capture is None:
        return {"failed": "A captured source is required"}
    allowed = {
        table.qualified_name: table
        for table in load_catalog(runner.artifacts, source.capture.catalog_key).tables
    }
    requested = event.get("tables")
    if (
        not isinstance(requested, list)
        or not requested
        or any(not isinstance(name, str) or name not in allowed for name in requested)
        or len(set(requested)) != len(requested)
    ):
        return {"failed": "Probe inputs must be explicit tables of this source"}
    return current_probe_inventory(
        session_for(source),
        [allowed[name] for name in sorted(requested)],
        catalog=target_for(source, get_settings()).catalog,
    )


def _file_attach(event: dict[str, Any]) -> dict[str, Any]:
    """Operators only (knoria_ops file-import attach): one collection of the copies bucket's
    files composed in order into one upload of the project (application.projects.
    file_attach), its input bound the operator's; prepared and imported as any upload then.
    Names and sizes said, no record read."""
    from adapters.warehouse.file_attach import S3Composer
    from application.projects.file_attach import (
        OPERATOR_LIMITS,
        AttachRequest,
        ComposeFailed,
        attach,
    )

    settings = get_settings()
    request = AttachRequest.model_validate({"name": event["name"], "pieces": event["pieces"]})
    if any(p.bucket != settings.copies_bucket for p in request.pieces):
        return {"failed": "a collection is composed from the copies bucket alone"}
    try:
        upload = attach(
            DynamoUploadRepository(settings.table_name),
            S3Composer(settings.datalake_bucket),
            event["project_id"],
            request,
            event["created_by"],
            OPERATOR_LIMITS,
        )
    except ComposeFailed as error:
        return {"failed": str(error)[:1000]}
    return {"upload_id": upload.id, "key": upload.key, "size": upload.size}


def _copy_manifest(event: dict[str, Any]) -> dict[str, Any]:
    """Operators only (knoria_ops warehouse-copy): every object a source's tables hold, as
    the engine reads them, listed with the customer's session and written as the import's
    manifest in our copies bucket (one JSON object a line). Counts said; no object read."""
    import json

    from adapters.warehouse.profile import glue_partitions
    from adapters.warehouse.source_access import session_for
    from adapters.warehouse.warehouse_copy import clients, listed
    from application.projects.source_store import load_catalog

    runner = _questions()
    source = runner.sources.get(event["project_id"], event["source_id"])
    if source is None or source.capture is None:
        return {"failed": f"소스 {event['source_id']}의 카탈로그가 없습니다."}
    session = session_for(source)
    customer_s3, _ = clients(session)
    catalog = load_catalog(runner.artifacts, source.capture.catalog_key)
    lines, objects, size = [], 0, 0
    for table in catalog.tables:
        parts = glue_partitions(session, table) if table.partition_keys else []
        locations = [p.get("StorageDescriptor", {}).get("Location", "") for p in parts]
        for location in locations or [table.location]:
            for o in listed(customer_s3, location):
                lines.append(json.dumps({"table": table.qualified_name, **o.model_dump()}))
                objects, size = objects + 1, size + o.size
    key = f"{event['import_id']}/manifest.jsonl"
    boto3.client("s3").put_object(
        Bucket=get_settings().copies_bucket, Key=key, Body="\n".join(lines).encode()
    )
    return {"manifest": key, "objects": objects, "bytes": size}


def _copy_objects(event: dict[str, Any]) -> dict[str, Any]:
    """Operators only (knoria_ops warehouse-copy): a batch of the manifest's objects copied
    (adapters.warehouse.warehouse_copy.copy_object): read with the customer's session,
    written with ours."""
    from concurrent.futures import ThreadPoolExecutor

    from adapters.warehouse.source_access import session_for
    from adapters.warehouse.warehouse_copy import clients, copy_object
    from core.sources.warehouse_copy import SourceObject

    runner = _questions()
    source = runner.sources.get(event["project_id"], event["source_id"])
    if source is None:
        return {"failed": f"소스 {event['source_id']}가 없습니다."}
    customer_s3, our_s3 = clients(session_for(source))
    bucket, import_id = get_settings().copies_bucket, event["import_id"]
    objects = [SourceObject.model_validate(o) for o in event["objects"]]
    with ThreadPoolExecutor(max_workers=4) as pool:
        done = list(
            pool.map(lambda o: copy_object(customer_s3, our_s3, o, bucket, import_id), objects)
        )
    return {"objects": [d.model_dump() for d in done]}


def _copy_catalog(event: dict[str, Any]) -> dict[str, Any]:
    """Operators only (knoria_ops warehouse-copy): a source's tables made again in our
    Glue database for the import (kcopy_<import>): the same definitions, read with the
    customer's session, their locations the copy's, every partition registered."""
    from adapters.warehouse.profile import glue_partitions
    from adapters.warehouse.source_access import session_for
    from adapters.warehouse.warehouse_copy import copy_catalog, glue_clients
    from application.projects.source_store import load_catalog

    runner = _questions()
    source = runner.sources.get(event["project_id"], event["source_id"])
    if source is None or source.capture is None:
        return {"failed": f"소스 {event['source_id']}의 카탈로그가 없습니다."}
    session = session_for(source)
    customer_glue, our_glue = glue_clients(session)
    catalog = load_catalog(runner.artifacts, source.capture.catalog_key)
    tables = [
        (t.database, t.name, glue_partitions(session, t) if t.partition_keys else [])
        for t in catalog.tables
    ]
    return copy_catalog(
        customer_glue,
        our_glue,
        tables,
        get_settings().copies_bucket,
        event["import_id"],
        install_names().copy_database_prefix + event["import_id"],
    )


def _copy_counts(event: dict[str, Any]) -> dict[str, Any]:
    """Operators only (knoria_ops warehouse-copy verify): each table's rows, per partition,
    counted by Athena in the source's own account (the customer's, or our copy's), by SQL
    made here from the catalog, never a person's: the copy is verified against the source
    to the row. Each query held to `max_scanned_bytes`."""
    from adapters.warehouse.analysis import source_query
    from application.projects.source_store import load_catalog
    from core.sources.warehouse_copy import count_sql

    runner = _questions()
    source = runner.sources.get(event["project_id"], event["source_id"])
    if source is None or source.capture is None:
        return {"failed": f"소스 {event['source_id']}의 카탈로그가 없습니다."}
    catalog = load_catalog(runner.artifacts, source.capture.catalog_key)
    run = source_query(source, lambda _: None, event.get("max_scanned_bytes"))
    counts, scanned = {}, 0
    for table in catalog.tables:
        try:
            result = run(count_sql(table))
        except QueryFailed as error:
            counts[table.name] = {"failed": str(error)[:300]}
            continue
        scanned += result.scanned_bytes
        counts[table.name] = {"/".join(str(v) for v in r[:-1]): int(r[-1]) for r in result.rows}
    return {"counts": counts, "scanned_bytes": scanned}


def _copy_connect(event: dict[str, Any]) -> dict[str, Any]:
    """Operators only (knoria_ops warehouse-copy connect): a new project, its owner the
    copied project's, whose one source is the copy (warehouse_copy, read with our role),
    its catalog captured; analysed as any source then."""
    import uuid

    from application.projects.repository import Project, Role
    from application.projects.source_store import (
        CaptureSummary,
        Source,
        WarehouseCopyConfig,
        catalog_key,
        save_catalog,
    )

    runner = _questions()
    projects = DynamoProjectRepository(get_settings().table_name)
    owners = [m.sub for m in projects.members(event["project_id"]) if m.role == Role.OWNER]
    if not owners:
        return {"failed": "복사한 프로젝트의 소유자가 없습니다."}
    now = datetime.now(UTC)
    project = Project(
        id=f"project-{uuid.uuid4().hex[:12]}",
        name=event["name"],
        description=event.get("description", ""),
        created_at=now,
        updated_at=now,
    )
    projects.create(project, owners[0])
    config = WarehouseCopyConfig(
        import_id=event["import_id"],
        glue_database=install_names().copy_database_prefix + event["import_id"],
    )
    catalog = glue_access.capture_catalog(boto3.Session(), [config.glue_database])
    source_id = f"source-{uuid.uuid4().hex[:12]}"
    key = catalog_key(project.id, source_id, catalog.captured_at)
    save_catalog(runner.artifacts, key, catalog)
    runner.sources.put(
        Source(
            id=source_id,
            project_id=project.id,
            kind="warehouse_copy",
            name=event["name"],
            config=config,
            capture=CaptureSummary(
                captured_at=catalog.captured_at, table_count=len(catalog.tables), catalog_key=key
            ),
            created_at=now,
            updated_at=now,
        )
    )
    return {"project_id": project.id, "source_id": source_id, "tables": len(catalog.tables)}


def _copy_delete(event: dict[str, Any]) -> dict[str, Any]:
    """Operators only (knoria_ops warehouse-copy delete): what the copy made, removed (its
    objects and its Glue database); the customer's side is never touched."""
    from adapters.warehouse.warehouse_copy import delete_copy, our_clients

    our_s3, our_glue = our_clients()
    import_id = event["import_id"]
    settings = get_settings()
    return delete_copy(
        our_s3,
        our_glue,
        settings.copies_bucket,
        import_id,
        install_names().copy_database_prefix + import_id,
    )


def _source_sample(event: dict[str, Any]) -> dict[str, Any]:
    """Recheck a source's current catalog before a bounded, raw single-table sample."""
    from application.projects.table_samples import SAMPLE_TIMEOUT_S, local_samples

    runner = _questions()
    source = runner.sources.get(event["project_id"], event["source_id"])
    if source is None:
        return {"failed": "소스를 찾을 수 없습니다.", "billing_known": True, "scanned_bytes": 0}
    sample = local_samples(runner.artifacts, partial(source_query, timeout_s=SAMPLE_TIMEOUT_S))
    try:
        return sample(source, event["database"], event["table"], event["sql"]).model_dump()
    except QueryFailed as error:
        return {
            "failed": str(error)[:1000],
            "scanned_bytes": error.scanned_bytes,
            "billing_known": error.billing_known,
        }


def _source_query(event: dict[str, Any]) -> dict[str, Any]:
    """A query the API asked for (an edit's effect measured before it is applied), or
    the answerer for a question (`question_id`: stopped here when its asker stops it).
    The caller guarded it over its person's scope; here it must still read only that
    source's tables and columns the active knowledge holds."""
    runner = _questions()
    project_id, source_id = event["project_id"], event["source_id"]
    source = runner.sources.get(project_id, source_id)
    if source is None:
        return {
            "failed": f"소스 {source_id}가 없습니다.",
            "billing_known": True,
            "scanned_bytes": 0,
        }
    asking = event.get("question_id")
    try:
        if (
            event.get("expected_catalog") is not None
            and target_for(source, get_settings()).catalog != event["expected_catalog"]
        ):
            raise ValueError("Source catalog changed after the bounded input review")
        guard_sql(event["sql"], source_columns(runner.snapshot(project_id), source_id))
        query = source_query(
            source,
            lambda _: None,
            event.get("max_scanned_bytes"),
            policy=event.get("policy"),
            stop=runner.stop_of(project_id, asking) if asking else None,
            **in_time(event.get("timeout_s")),
        )
    except Exception as error:
        return {"failed": str(error)[:1000], "billing_known": True, "scanned_bytes": 0}
    try:
        result = query(event["sql"])
    except Cancelled as stopped:
        return {
            "failed": "question.cancelled",
            "cancelled": True,
            "scanned_bytes": stopped.scanned_bytes,
            "billing_known": stopped.billing_known,
        }
    except ScanStopped as error:
        return {
            "failed": str(error)[:1000],
            "transient": False,
            "stopped_bytes": error.scanned_bytes,
            "billing_known": error.billing_known,
        }
    except QueryFailed as error:
        return {
            "failed": str(error)[:1000],
            "transient": error.transient,
            "scanned_bytes": error.scanned_bytes,
            "billing_known": error.billing_known,
        }
    return {
        "columns": result.columns,
        "rows": result.rows,
        "scanned_bytes": result.scanned_bytes,
        "truncated": result.truncated,
        "types": list(result.types),
        "billing_known": result.billing_known,
    }


ACTIONS = {
    "republish_publish": lambda: _republish_round,
    "republish_finish": lambda: _republish().finish,
    "republish_fail": lambda: partial(_republish().finish, failed=True),
    "prepare": lambda: _analysis().prepare,
    "profile": lambda: _analysis().profile,
    "profile_failed": lambda: _analysis().profile_failed,
    "link": lambda: _analysis().link,
    "interpret": lambda: _analysis().interpret,
    "interpret_failed": lambda: _analysis().interpret_failed,
    "publish": lambda: _analysis().publish,
    "finalize": lambda: _analysis().finalize,
    "fail": lambda: _analysis().fail,
    "csv_prepare": lambda: _csv_import().prepare,
    "csv_import_table": lambda: _csv_import().import_table,
    "csv_finalize": lambda: _csv_import().finalize,
    "csv_fail": lambda: _csv_import().fail,
    "json_prepare": lambda: _json_preparation().run,
    "context_prepare": lambda: _context_prepare,
    "context_apply": lambda: _context_apply,
    "context_fail": lambda: _context_fail,
    "collection_prepare": lambda: _collections().prepare,
    "collection_enqueue": lambda: _collections().enqueue,
    "collection_finish": lambda: _collections().finish,
    "collection_fail": lambda: _collections().fail,
    "web_preview": lambda: _web_sources().preview,
    "web_crawl": lambda: _web_sources().crawl,
    "web_assemble": lambda: _web_sources().assemble,
    "web_confirm": lambda: _web_sources().confirm,
    "web_summarize": lambda: _web_sources().summarize,
    "web_fail": lambda: _web_fail,
    "document_queue_claim": lambda: _queue_claim,
    "document_queue_done": lambda: _queue_done,
    "document_transcribe": lambda: _documents().transcribe,
    "document_prepare": lambda: _documents().prepare,
    "document_read_page": lambda: _documents().read_page,
    "document_batches": lambda: _documents().batches,
    "document_analyze_page": lambda: _documents().analyze_page,
    "document_wave": lambda: _documents().wave,
    "document_extract": lambda: _documents().extract,
    "document_extract_failed": lambda: _documents().extract_failed,
    "document_publish": lambda: _documents().publish,
    "document_fail": lambda: _documents().fail,
    "ask": lambda: partial(ahead.ask, _questions()),
    "ahead": lambda: partial(ahead.begin, _questions(), _chat_turns()),
    "wake": lambda: _questions().wake,
    "measure": lambda: _measure,
    "delete_project": lambda: _delete_project,
    "compare": lambda: _compare,
    "full_result": lambda: _full_result,
    "evaluate_registered": lambda: _evaluate_registered,
    "athena_glue": lambda: _athena_glue,
    "source_query": lambda: _source_query,
    "source_sample": lambda: _source_sample,
    "translate": lambda: _translate,
    "translate_documents": lambda: _translate_documents,
    "link_document": lambda: _link_document,
    "document_bearings": lambda: _document_bearings,
    "register_document": lambda: _register_document,
    "documents_before_tables": lambda: _documents_before_tables,
    "document_field_dictionaries": lambda: _field_dictionaries,
    "knowledge_index": lambda: _knowledge_index,
    "verified_prepare": lambda: _verified_prepare,
}


# The actions that act on a deleted project: its erasure, and the sweep.
_UNFENCED = {"delete_project", "redrive_erasures"}
# The actions that end within the invocation's own time, told what is left of it.
_TIMED = {
    "redrive_erasures",
    "link",
    "publish",
    "republish_publish",
    "evaluate_registered",
    "translate",
    "translate_documents",
    "document_publish",
    "document_bearings",
    "register_document",
    "documents_before_tables",
    "document_field_dictionaries",
}


def _remaining(context: Any) -> Callable[[], float]:
    """Seconds left of this invocation (none told, outside Lambda: no end)."""
    if context is None:
        return lambda: math.inf
    return lambda: context.get_remaining_time_in_millis() / 1000


@cache
def _records() -> DynamoRecords:
    return DynamoRecords(get_settings().table_name)


def project_open(project_id: str) -> bool:
    """Whether the project is not deleted (nor being deleted): a job for one stops.
    Run where app.py keeps records in memory (no table, outside Lambda) there is no
    record to read: open. A deployed worker without its table is a fault, not open."""
    if not get_settings().table_name:
        if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
            raise RuntimeError("the worker runs without KNORIA_TABLE_NAME")
        return True
    return _records().state(project_id) == "active"


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    if not isinstance(event, dict) or "result_key" in event:
        raise ValueError("the analysis worker does not accept operator result keys")
    return _handle(dict(event), context)


def _handle(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return dispatch(event, context, ACTIONS)


def dispatch(
    event: dict[str, Any],
    context: Any,
    actions: dict[str, Callable[[], Callable[..., Any]]],
) -> dict[str, Any]:
    """Run one entrypoint's allowlist with the shared project fence and cleanup."""
    action = event.pop("action", None)
    if not isinstance(action, str) or action not in actions:
        raise ValueError(f"unknown action: {action!r}")
    said = {"action": action, "project": event.get("project_id", "")}
    project = event.get("project_id")
    if project and action not in _UNFENCED and not project_open(project):
        # Its owner deleted it: nothing of this job is written (what a write that
        # lands after the erasure leaves is erased again by the sweep).
        log.info("action", extra=said | {"outcome": "project.deleted"})
        return {"skipped": "project.deleted"}
    started = time.monotonic()
    try:
        run = actions[action]()
        # The sweep, a link and a publish read how long this invocation has left.
        done = run(event, _remaining(context)) if action in _TIMED else run(event)
    except Exception:
        log.exception("action failed", extra=said | {"ms": _since(started), "outcome": "raised"})
        raise
    finally:
        # What this job left is not the next one's to start from: a warm container ran a
        # publish's four rounds from 1617 to 2047 of 2048 MB, the last one thrashing past
        # its 15 minutes inside the version's write.
        process_memory.release()
    log.info(
        "action",
        extra=said
        | {
            "ms": _since(started),
            "outcome": "done",
            "peak_mb": process_memory.peak_mb(),
            "resident_mb": process_memory.resident_mb(),
        },
    )
    return done


def _since(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
