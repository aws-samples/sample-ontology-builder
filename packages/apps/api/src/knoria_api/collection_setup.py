"""Collection services; read-only backends do not construct workflow launchers."""

from typing import Any

from fastapi import FastAPI

from adapters.persistence.document_collections import (
    DynamoCollectionReader,
    DynamoCollectionRepository,
)
from application.documents.collection_store import InMemoryCollectionRepository, VisibleDocuments
from application.documents.collections import Collections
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
        analysis_profile=settings.llm_model_id,
    )
    state.document_reads = VisibleDocuments(state.documents, state.document_collection_records)
    state.document_search.documents = state.document_reads
    # A collection's search is one query of the vector index, filtered to the collection.
    state.document_search.collection_documents = state.document_collections.searchable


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
    _reads(app, settings, records)
    state = app.state
    if settings.document_collection_state_machine_arn:
        state.collection_starter = StepFunctionsCollectionStarter(
            settings.document_collection_state_machine_arn
        )
    elif getattr(state, "document_starter", None) and hasattr(state.document_starter, "_pipeline"):
        state.collection_starter = InlineCollectionStarter(
            state.document_collections, state.document_starter._pipeline
        )
