"""Document grants independent of database scope.

Existing documents keep the historical whole-data requirement. Explicit per-document
or collection grants admit scoped members; access to a related DB never grants access
to a document. Old readers safely remain more restrictive when a grant is present.
"""

from collections.abc import Iterable

from pydantic import BaseModel, ConfigDict, Field

from application.knowledge.expansion_store import ExpansionRepository
from application.projects.access import Role, require
from application.refusals import Refused
from core.documents.model import Document
from core.query.firewall import EVERYTHING

PREFIX = "DOCUMENT_ACCESS#"


class DocumentGrant(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    readers: tuple[str, ...] = Field(default=(), max_length=200)
    reason: str = Field(min_length=1, max_length=1000)
    decided_by: str
    # An allow-list for otherwise scoped readers, not a denial of whole-data access.
    mode: str = "additional_readers"


class DocumentAccess:
    def __init__(self, projects, records: ExpansionRepository):
        self.projects, self.records = projects, records

    def grants(self, project: str) -> dict[str, DocumentGrant]:
        after, found = "", {}
        while True:
            rows, following = self.records.page(project, PREFIX, 100, after)
            for row in rows:
                found[row.key.removeprefix(PREFIX)] = DocumentGrant.model_validate(row.data)
            if following is None:
                return found
            after = following

    def allows(self, project: str, user: str, document: Document, grants=None) -> bool:
        if document.project_id != project or self.projects.role_of(project, user) is None:
            return False
        if self.projects.scope_of(project, user) == EVERYTHING:
            return True
        candidates = [f"document:{document.id}"]
        if document.source:
            candidates.append(f"collection:{document.source.collection_id}")
        for key in candidates:
            value = (
                grants.get(key) if grants is not None else self.records.get(project, PREFIX + key)
            )
            if value:
                policy = (
                    value
                    if isinstance(value, DocumentGrant)
                    else DocumentGrant.model_validate(value.data)
                )
                if user in policy.readers:
                    return True
        return False

    def require(self, project: str, user: str, document: Document) -> None:
        require(self.projects, project, user, Role.VIEWER)
        if not self.allows(project, user, document):
            # Same answer for absent and unauthorized documents.
            raise Refused(404, "문서를 찾을 수 없습니다.")

    def set_grant(
        self,
        project: str,
        user: str,
        target: str,
        readers: Iterable[str],
        reason: str,
        revision: int | None,
    ) -> None:
        require(self.projects, project, user, Role.OWNER)
        if not target.startswith(("document:", "collection:")):
            raise ValueError("Document grant needs a document or collection target")
        subjects = tuple(sorted(set(readers)))
        if any(self.projects.role_of(project, sub) is None for sub in subjects):
            raise Refused(422, "프로젝트 멤버에게만 자료 읽기를 허용할 수 있습니다.")
        grant = DocumentGrant(readers=subjects, reason=reason, decided_by=user)
        key = PREFIX + target
        self.records.transact(
            project,
            {key: revision},
            {key: grant.model_dump(mode="json")},
        )
