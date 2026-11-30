"""The install's search index, of the backend it was installed with (KNORIA_SEARCH_BACKEND):
an S3 vector bucket (the default: s3vectors_search.py), LanceDB on S3 Express One Zone
through the search service Lambda (lance_search.py), or an OpenSearch Serverless collection
(search_index.py). Each process is handed only the capabilities its role is granted
(application.search.search_index.SearchIndex), whichever the backend.
"""

from typing import Any

from application.search.search_index import SearchIndex
from application.settings import Settings


def backend(settings: Settings) -> str:
    """The backend this install searches with; "" when it has none (local runs)."""
    if settings.search_backend == "s3vectors":
        return "s3vectors" if settings.search_vector_bucket else ""
    if settings.search_backend == "lancedb":
        return "lancedb" if settings.search_function_name else ""
    if settings.search_backend == "opensearch":
        return "opensearch" if settings.search_endpoint else ""
    # Installed before the choice: an OpenSearch endpoint said it.
    return "opensearch" if settings.search_endpoint else ""


def marker(settings: Settings) -> str:
    """What a document record says once its chunks are in this install's index (Document.
    search_index): another backend's records are not this one's (knoria_ops
    search-backfill loads them)."""
    from application.documents.document_search import INDEXED

    return {"lancedb": "lancedb-1", "s3vectors": "s3vectors-1"}.get(backend(settings), INDEXED)


def search_index(
    settings: Settings,
    *,
    put: bool = False,
    delete: bool = False,
    search: bool = False,
    visible: bool = False,
    interactive: bool = False,
) -> SearchIndex | None:
    """The capabilities asked for, on the install's backend; None when it has none.
    `interactive`: a deletion in a person's request, held to a request's time."""
    chosen = backend(settings)
    if not chosen:
        return None
    parts: dict[str, Any] = {}
    if chosen == "s3vectors":
        from adapters.persistence import s3vectors_search as s3v

        bucket = settings.search_vector_bucket
        if put:
            parts["put"] = s3v.S3VectorsPut(bucket)
        if delete:
            parts["delete"] = s3v.S3VectorsDelete(bucket, interactive=interactive)
        if search:
            parts["search"] = s3v.S3VectorsQuery(bucket)
        if visible:
            parts["visible"] = s3v.S3VectorsVisible(bucket)
        return SearchIndex(**parts, filter_values=s3v.FILTER_VALUES, marks_current=True)
    if chosen == "lancedb":
        from adapters.persistence import lance_search as lance

        name = settings.search_function_name
        if put:
            parts["put"] = lance.LancePut(name)
        if delete:
            parts["delete"] = lance.LanceDelete(name, interactive=interactive)
        if search:
            parts["search"] = lance.LanceQueryCall(name)
        if visible:
            parts["visible"] = lance.LanceVisible(name)
    else:
        from adapters.persistence import search_index as aoss

        endpoint = settings.search_endpoint
        if put:
            parts["put"] = aoss.SearchPut(endpoint)
        if delete:
            parts["delete"] = aoss.SearchDelete(endpoint, interactive=interactive)
        if search:
            parts["search"] = aoss.SearchQueryCall(endpoint)
        if visible:
            parts["visible"] = aoss.SearchVisible(endpoint)
    return SearchIndex(**parts)
