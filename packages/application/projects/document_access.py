"""Document grants independent of database scope.

Existing documents keep the historical whole-data requirement. Explicit per-document
or collection grants admit scoped members; access to a related DB never grants access
to a document. Old readers safely remain more restrictive when a grant is present.

What is granted is part of what a member's scope says they read (`granted`, put in it by
the project repository's scope_of): the knowledge, the questions asked of it and the
answers read again are held to the documents as they are to the tables.
"""

import builtins
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from application.documents.collection_store import Collection
from application.knowledge.expansion_store import ExpansionConflict, ExpansionRepository, every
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


class Collections(Protocol):
    def get(self, project: str, id: str) -> Collection | None: ...


class Documents(Protocol):
    def list(self, project_id: str) -> builtins.list[Document]: ...


class Collected(Mapping[str, str]):
    """The collection each document of those granted is of, by its id (core.query.firewall.
    DataScope.collected): those they hold now, and the earlier editions of theirs. A page
    imported again with new text is another document, which names those before it, and what
    was approved from one of them is still of its collection. `earlier` reads them, once,
    when a document is asked for that no collection holds now."""

    def __init__(self, held: Mapping[str, str], earlier: Callable[[], Mapping[str, str]]) -> None:
        self._held, self._earlier = held, earlier
        self._read: Mapping[str, str] | None = None

    def __getitem__(self, document: str) -> str:
        if document in self._held or not document or not self._held:
            return self._held[document]
        if self._read is None:
            self._read = self._earlier()
        return self._read[document]

    def __iter__(self) -> Iterator[str]:
        return iter(self._held)

    def __len__(self) -> int:
        return len(self._held)


def grants_of(records: ExpansionRepository, project: str) -> dict[str, DocumentGrant]:
    """Each target granted in the project (document:<id>, collection:<id>), and to whom."""
    return {
        row.key.removeprefix(PREFIX): DocumentGrant.model_validate(row.data)
        for row in every(records, project, PREFIX)
    }


def granted(
    records: ExpansionRepository,
    collections: Collections,
    documents: Documents,
    project: str,
    user: str,
) -> tuple[frozenset[str], Mapping[str, str]]:
    """What `user`, kept to part of the project's data, was granted of its documents: the
    targets naming them as a reader (core.query.firewall.DataScope.documents), and the
    collection each document of those collections is of, by its id (DataScope.collected):
    knowledge says which document it is from and not which collection. Read now."""
    targets = frozenset(
        target for target, grant in grants_of(records, project).items() if user in grant.readers
    )
    collected: dict[str, str] = {}
    for target in sorted(targets):
        kind, _, id = target.partition(":")
        held = collections.get(project, id) if kind == "collection" else None
        if held is not None:
            for document in (*held.document_ids, *held.retained_document_ids, *held.pending_ids()):
                collected.setdefault(document, target)

    def earlier() -> dict[str, str]:
        return {
            before: target
            for document in documents.list(project)
            if document.source
            and (target := f"collection:{document.source.collection_id}") in targets
            for before in document.source.previous_document_ids
        }

    return targets, Collected(collected, earlier)


def sources_of(documents: Iterable[Document], scope: DataScope) -> set[str]:
    """What a person of `scope` reads of a project's documents, as a text of the knowledge
    names what it is taken from (DataScope.reads_source): a collection they may read, once;
    of the others, each document."""
    found: dict[str, str] = {}
    for document in documents:
        held = document.source
        whole = f"collection:{held.collection_id}:{held.import_id}" if held else ""
        if held and scope.reads_source(whole):
            found[held.collection_id] = whole
        elif scope.reads_document(document.id):
            found[document.id] = f"document:{document.id}"
    return set(found.values())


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
        return grants_of(self.records, project)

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
