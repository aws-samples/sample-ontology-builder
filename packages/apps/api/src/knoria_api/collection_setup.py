"""Collection services; read-only backends do not construct workflow launchers."""

from typing import Any

from fastapi import FastAPI

from adapters.persistence.document_collections import (
    DynamoCollectionReader,
    DynamoCollectionRepository,
)
from application.documents.collection_store import InMemoryCollectionRepository, VisibleDocuments
from application.documents.collections import Collections
from application.documents.import_spend import InMemoryImportSpend
from application.documents.web_sources import WebSources, tier_readings
from application.documents.web_store import InMemoryWebSources
from application.settings import Settings
from knoria_api import realtime


def _reads(app: FastAPI, settings: Settings, records: Any) -> None:
    state = app.state
    state.document_collection_records = realtime.observed(
        records, "document_collection", realtime.local(app)
    )
    state.document_collections = Collections(
        state.document_collection_records,
        state.documents,
        state.document_files,
        state.knowledge,
        state.artifacts,
        getattr(state, "knowledge_changes", None),
        analysis_profile=settings.llm_model_id
        + (
            f":{settings.document_reextract_generation}"
            if settings.document_reextract_generation
            else ""
        ),
        expansion=getattr(state, "expansion_intake", None),
    )
    state.document_reads = VisibleDocuments(state.documents, state.document_collection_records)
    state.document_search.documents = state.document_reads
    # A collection's search is one query of the vector index, filtered to the collection.
    state.document_search.collection_documents = state.document_collections.searchable
    from adapters.persistence.expansion_store import DynamoExpansionReader
    from application.documents.source_knowledge import SourceKnowledgeStore

    if not hasattr(state, "expansion_records"):
        state.expansion_records = DynamoExpansionReader(settings.table_name)
    state.source_knowledge = SourceKnowledgeStore(
        state.expansion_records,
        state.document_files,
        state.documents,
        state.document_collection_records,
        state.knowledge,
    )
    state.document_collections.source_knowledge = state.source_knowledge
    starter = getattr(state, "document_starter", None)
    if starter is not None and hasattr(starter, "_pipeline"):
        starter._pipeline.source_knowledge = state.source_knowledge


def attach_readonly(app: FastAPI, settings: Settings) -> None:
    _reads(app, settings, DynamoCollectionReader(settings.table_name))


def attach(app: FastAPI, settings: Settings) -> None:
    from adapters.execution.document_collections import (
        InlineCollectionStarter,
        StepFunctionsCollectionStarter,
    )

    records = (
        DynamoCollectionRepository(settings.table_name)
        if settings.table_name
        else InMemoryCollectionRepository()
    )
    if isinstance(records, InMemoryCollectionRepository):
        records.source_epoch = app.state.knowledge.source_epoch
    _reads(app, settings, records)
    state = app.state
    _web_sources(app, settings)
    if settings.document_collection_state_machine_arn:
        state.collection_starter = StepFunctionsCollectionStarter(
            settings.document_collection_state_machine_arn
        )
    elif getattr(state, "document_starter", None) and hasattr(state.document_starter, "queue"):
        # Local runs: the import's documents wait in the same in-process queue as any
        # document, one analyzed at a time; their vectors are the in-memory index's.
        queue = state.document_starter.queue
        collections = state.document_collections
        collections.queue = queue
        collections.drop_vectors = state.document_search.forget
        queue.turns.record = collections.record_document
        queue.turns.collection_current = collections.current_job
        # An import's budget holds in local runs too: its documents' calls counted here.
        spend = InMemoryImportSpend()
        collections.spend = spend
        state.document_starter._pipeline.spend = spend
        queue.turns.collection_budget = collections.over_budget
        queue.turns.reindex = state.document_search.reindex
        queue.finish = lambda event: _finish(collections, event)
        state.collection_starter = InlineCollectionStarter(collections, state.web_sources)


def _web_sources(app: FastAPI, settings: Settings) -> None:
    """Web sites as document sources: their records, the guard a start URL is checked
    by, the collection their pages are imported into (application.documents.web_sources)."""
    from adapters.models.document_pipeline import overview_with_bedrock
    from adapters.persistence.web_sources import DynamoWebSources
    from adapters.web.fetcher import check_public, site_fetcher
    from application.projects.repository import knowledge_languages

    state = app.state
    state.web_sources = WebSources(
        DynamoWebSources(settings.table_name) if settings.table_name else InMemoryWebSources(),
        state.document_files,
        state.document_collections,
        lambda scope: site_fetcher(scope.origin, settings.web_source_per_second),
        check_url=check_public,
        tier_models=tier_readings(settings.llm_model_id, settings.document_tier_models),
        overview=overview_with_bedrock(settings.llm_model_id),
        language_of=lambda project_id: knowledge_languages(state.projects, project_id)[0],
    )


def _finish(collections: Collections, event: dict[str, Any]) -> None:
    """As the state machine's finish: a failure fails the import (collection_fail)."""
    try:
        collections.finish(event)
    except Exception as error:
        collections.fail({**event, "error": str(error)})
