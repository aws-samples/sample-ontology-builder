"""Project-level conversational capabilities, independent of a database connection."""

from fastapi import FastAPI


def project_agent_enabled(app: FastAPI, project: str, user: str) -> bool:
    state = app.state
    if getattr(state, "agent_chat", False):
        return True
    if not getattr(state, "document_chat", False):
        return False
    scope = state.projects.scope_of(project, user)
    # Document tools require the whole-data scope; SQL-only scoped chat is unchanged.
    if scope.tables is not None or scope.denied_columns:
        return False
    active = state.knowledge.active(project)
    if active is not None and active.tables == 0:
        return True
    collections = getattr(state, "document_collection_records", None)
    if collections is not None and any(head.document_ids for head in collections.list(project)):
        return True
    documents = getattr(state, "document_reads", None) or getattr(state, "documents", None)
    return documents is not None and any(
        document.analysis_version is not None
        for document in documents.list(project, standalone=True)
    )
