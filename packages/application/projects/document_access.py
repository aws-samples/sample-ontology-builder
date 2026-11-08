"""Document grants independent of database scope.

Existing documents keep the historical whole-data requirement. Explicit per-document
or collection grants admit scoped members; access to a related DB never grants access
to a document. Old readers safely remain more restrictive when a grant is present.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from application.knowledge.expansion_store import ExpansionConflict, ExpansionRepository
from application.projects.access import Role, require
from application.refusals import Refused
from core.documents.model import Document
from core.query.firewall import EVERYTHING, DataScope

PREFIX = "DOCUMENT_ACCESS#"
ACCESS_EPOCH = "DOCUMENT_ACCESS_EPOCH"
CHANGE_PREFIX = "DOCUMENT_ACCESS_CHANGE#"


class DocumentGrant(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    readers: tuple[str, ...] = Field(default=(), max_length=200)
    reason: str = Field(min_length=1, max_length=1000)
    decided_by: str
    # An allow-list for otherwise scoped readers, not a denial of whole-data access.
    mode: str = "additional_readers"


class DocumentGrantChange(BaseModel):
    """One committed decision; no previous grant is distinct from an empty allow-list."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str
    project_id: str
    target: str
    revision: int = Field(ge=1)
    actor: str
    at: datetime
    before: DocumentGrant | None
    after: DocumentGrant


@dataclass(frozen=True)
class DocumentPolicy:
    project: str
    user: str
    member: bool
    whole: bool
    grants: dict[str, DocumentGrant]

    def allows(self, document: Document) -> bool:
        if not self.member or document.project_id != self.project:
            return False
        if self.whole:
            return True
        targets = [f"document:{document.id}"]
        if document.source:
            targets.append(f"collection:{document.source.collection_id}")
        return any(
            self.user in self.grants[target].readers for target in targets if target in self.grants
        )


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

    def changes(
        self, project: str, user: str, target: str | None = None
    ) -> list[DocumentGrantChange]:
        """An owner's recorded grant decisions, oldest first, including deleted targets."""
        require(self.projects, project, user, Role.OWNER)
        if target is not None and not target.startswith(("document:", "collection:")):
            raise ValueError("Document grant needs a document or collection target")
        after = ""
        found: list[DocumentGrantChange] = []
        while True:
            rows, following = self.records.page(project, CHANGE_PREFIX, 100, after)
            for row in rows:
                change = DocumentGrantChange.model_validate(row.data)
                if change.project_id != project:
                    raise ValueError("Document grant audit does not match its project partition")
                if target is None or change.target == target:
                    found.append(change)
            if following is None:
                return sorted(found, key=lambda change: (change.at, change.id))
            after = following

    def policy(
        self,
        project: str,
        user: str,
        *,
        scope: DataScope | None = None,
        member: bool | None = None,
        grants: dict[str, DocumentGrant] | None = None,
    ) -> DocumentPolicy:
        """One request's authorization snapshot; evaluating documents performs no I/O."""
        if member is None:
            member = self.projects.role_of(project, user) is not None
        if scope is None and member:
            scope = self.projects.scope_of(project, user)
        whole = member and scope == EVERYTHING
        return DocumentPolicy(
            project,
            user,
            member,
            whole,
            {} if whole or not member else self.grants(project) if grants is None else grants,
        )

    def allows(self, project: str, user: str, document: Document, grants=None) -> bool:
        return self.policy(project, user, grants=grants).allows(document)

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
        """Commit the grant, access epoch and a create-only audit row together."""
        require(self.projects, project, user, Role.OWNER)
        if not target.startswith(("document:", "collection:")):
            raise ValueError("Document grant needs a document or collection target")
        subjects = tuple(sorted(set(readers)))
        if any(self.projects.role_of(project, sub) is None for sub in subjects):
            raise Refused(422, "프로젝트 멤버에게만 자료 읽기를 허용할 수 있습니다.")
        grant = DocumentGrant(readers=subjects, reason=reason, decided_by=user)
        key = PREFIX + target
        current = self.records.get(project, key)
        if (current.revision if current else None) != revision:
            raise ExpansionConflict("The reviewed registry state changed")
        change = DocumentGrantChange(
            id=uuid4().hex,
            project_id=project,
            target=target,
            revision=(revision or 0) + 1,
            actor=user,
            at=datetime.now(UTC),
            before=DocumentGrant.model_validate(current.data) if current else None,
            after=grant,
        )
        change_key = f"{CHANGE_PREFIX}{change.at.isoformat()}#{change.id}"
        for attempt in range(3):
            epoch = self.records.get(project, ACCESS_EPOCH)
            try:
                # The caller's revision fences the before snapshot even when another
                # target changes the epoch. A failed audit put rolls back all three rows.
                self.records.transact(
                    project,
                    {
                        key: revision,
                        ACCESS_EPOCH: epoch.revision if epoch else None,
                        change_key: None,
                    },
                    {
                        key: grant.model_dump(mode="json"),
                        ACCESS_EPOCH: {},
                        change_key: change.model_dump(mode="json"),
                    },
                )
                break
            except ExpansionConflict:
                if attempt == 2:
                    raise
        callback = getattr(self, "on_changed", None)
        if callback:
            callback(project)
