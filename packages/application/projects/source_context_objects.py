"""Where source-context objects are kept, and how a confirmed revision is read: the read
side the question path and the routes share with the service that writes them."""

import re

from application.artifacts import ArtifactStore
from application.documents.document_store import document_prefix
from core.knowledge.model import KnowledgeSnapshot
from core.outside_errors import error_code
from core.source_context.model import ContextError, MaterialRef, Revision


def missing(error: Exception) -> bool:
    """An object that is not there: the in-memory stores' KeyError, or S3's answer."""
    return isinstance(error, KeyError | FileNotFoundError) or error_code(error) in {
        "NoSuchKey",
        "NotFound",
        "404",
    }


def material_key(project: str, ref: MaterialRef) -> str:
    return (
        f"{document_prefix(project, ref.document_id)}/source-context/"
        f"{ref.analysis_version}-{ref.purpose}-{ref.parser_version}-{ref.sha256[:16]}.json"
    )


def matches_key(project: str, draft: str, digest: str) -> str:
    return f"projects/{project}/source-context/drafts/{draft}/matches/{digest}.json"


def revision_key(project: str, source: str, revision: str) -> str:
    if not re.fullmatch(r"[a-f0-9]{64}", revision) or "/" in source or "/" in project:
        raise ContextError("설명 자료 revision의 형식이 올바르지 않습니다.")
    return f"projects/{project}/sources/{source}/context/{revision}/revision.json"


def read_revision(artifacts: ArtifactStore, project: str, source: str, revision: str) -> Revision:
    """A confirmed revision, refused unless it is the one of this project and source."""
    found = Revision.model_validate_json(
        artifacts.get_json(revision_key(project, source, revision))
    )
    if (found.project_id, found.source_id, found.id) != (project, source, revision) or (
        found.context.source_id != source
    ):
        raise ContextError("설명 자료 revision의 범위가 다릅니다.")
    return found


def load_revisions(artifacts: ArtifactStore, snapshot: KnowledgeSnapshot) -> list[Revision]:
    revisions = []
    sources = {t.source_id for t in snapshot.tables}
    for source, ref in snapshot.source_context.items():
        if source not in sources:
            continue
        revisions.append(read_revision(artifacts, snapshot.project_id, source, ref))
    return revisions
