"""Project-level conversational capabilities, independent of a database connection."""

from fastapi import FastAPI

from core.query.firewall import EVERYTHING


def project_agent_enabled(app: FastAPI, project: str, user: str) -> bool:
    state = app.state
    if getattr(state, "agent_chat", False):
        return True
    if not getattr(state, "document_chat", False):
        return False
    scope = state.projects.scope_of(project, user)
    if scope != EVERYTHING:
        access = getattr(state, "document_access", None)
        documents = getattr(state, "document_reads", None)
        policy = access.policy(project, user, scope=scope) if access else None
        return (
            policy is not None
            and documents is not None
            and any(
                document.analysis_version is not None and policy.allows(document)
                for document in documents.list(project)
            )
        )
    active = state.knowledge.active(project)
    if active is not None and active.tables == 0:
        return True
    collections = getattr(state, "document_collection_records", None)
    if collections is not None and any(head.document_ids for head in collections.list(project)):
        return True
    documents = getattr(state, "document_reads", None) or getattr(state, "documents", None)
    return documents is not None and any(
        document.analysis_version is not None for document in documents.list(project)
    )
