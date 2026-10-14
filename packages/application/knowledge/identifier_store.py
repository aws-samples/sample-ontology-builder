"""Persistent identity assignments, independently of names and immutable knowledge versions."""

import hashlib
import json
import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


def locator(*parts: str) -> str:
    return hashlib.sha256(
        json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


class IdentifierConflict(ValueError):
    pass


class TableIdentity(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str = Field(pattern=r"^table_[0-9a-f]{32}$")
    project_id: str
    source_id: str
    database: str
    name: str
    created_at: datetime
    revision: int = 1

    @property
    def location(self) -> str:
        return locator(self.source_id, self.database, self.name)


MemberKind = Literal["metric", "join", "code_domain", "code_set", "shared_axis"]


class MemberIdentity(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str
    project_id: str
    source_id: str
    kind: MemberKind
    # A structured, source-local key. Data values and labels are not part of this key.
    local_key: str


class MigrationRun(BaseModel):
    id: str
    project_id: str
    manifest_key: str
    base_version: int
    source_revision: int
    created_by: str
    created_at: datetime
    revision: int = 1
    status: Literal["prepared", "candidate", "verified", "promoted", "failed"] = "prepared"
    candidate_version: int | None = None
    verification_key: str = ""
    error: str = ""


MIGRATION_LEASE = timedelta(minutes=5)


class IdentifierRepository(Protocol):
    def table(
        self,
        project: str,
        source: str,
        database: str,
        name: str,
        *,
        proposed_id: str | None = None,
    ) -> TableIdentity: ...
    def member(
        self,
        project: str,
        source: str,
        kind: MemberKind,
        local_key: str,
        *,
        existing_id: str | None = None,
        seed: bool = False,
    ) -> MemberIdentity: ...
    def rename(
        self,
        identity: TableIdentity,
        database: str,
        name: str,
    ) -> TableIdentity: ...
    def migration(self, project: str, id: str) -> MigrationRun | None: ...
    def start_migration(self, run: MigrationRun) -> MigrationRun: ...
    def claim_migration(self, project: str, id: str) -> str: ...
    def renew_migration(self, project: str, id: str, token: str) -> None: ...
    def save_migration(self, run: MigrationRun, token: str) -> MigrationRun: ...
    def release_migration(self, project: str, id: str, token: str) -> None: ...


class InMemoryIdentifierRepository:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.tables: dict[tuple[str, str], TableIdentity] = {}
        self.by_id: dict[tuple[str, str], TableIdentity] = {}
        self.members: dict[tuple[str, str], MemberIdentity] = {}
        self.member_ids: dict[tuple[str, str, str], MemberIdentity] = {}
        self.retired: set[tuple[str, str]] = set()
        self._migrations: dict[tuple[str, str], MigrationRun] = {}
        self._migration_claims: dict[tuple[str, str], tuple[str, datetime]] = {}

    def table(self, project, source, database, name, *, proposed_id=None):
        key = (project, locator(source, database, name))
        with self._lock:
            if key in self.retired:
                raise IdentifierConflict(
                    "Retired physical location requires explicit new registration"
                )
            if found := self.tables.get(key):
                if proposed_id is not None and proposed_id != found.id:
                    raise IdentifierConflict("The registry changed after the manifest was prepared")
                return found
            made = TableIdentity(
                id=proposed_id or "table_" + uuid.uuid4().hex,
                project_id=project,
                source_id=source,
                database=database,
                name=name,
                created_at=datetime.now(UTC),
            )
            if (project, made.id) in self.by_id:
                raise IdentifierConflict(
                    "The proposed table ID already belongs to another location"
                )
            self.tables[key] = made
            self.by_id[(project, made.id)] = made
            return made

    def member(self, project, source, kind, local_key, *, existing_id=None, seed=False):
        key = (project, locator(source, kind, local_key))
        with self._lock:
            if found := self.members.get(key):
                if not seed and existing_id is not None and existing_id != found.id:
                    raise IdentifierConflict("The member already has another persistent ID")
                return found
            made = MemberIdentity(
                id=existing_id or f"{kind}_{uuid.uuid4().hex}",
                project_id=project,
                source_id=source,
                kind=kind,
                local_key=local_key,
            )
            owner_key = (project, kind, made.id)
            if owner_key in self.member_ids:
                raise IdentifierConflict(
                    "This member ID already belongs to another source or definition"
                )
            self.members[key] = made
            self.member_ids[owner_key] = made
            return made

    def rename(self, identity, database, name):
        old_key = (identity.project_id, identity.location)
        new_key = (identity.project_id, locator(identity.source_id, database, name))
        with self._lock:
            if self.tables.get(old_key) != identity:
                raise IdentifierConflict("Table identity changed")
            if old_key == new_key:
                return identity
            if new_key in self.tables or new_key in self.retired:
                raise IdentifierConflict("The new physical location already has a history")
            changed = identity.model_copy(
                update={
                    "database": database,
                    "name": name,
                    "revision": identity.revision + 1,
                }
            )
            del self.tables[old_key]
            self.retired.add(old_key)
            self.tables[new_key] = changed
            self.by_id[(identity.project_id, identity.id)] = changed
            return changed

    def migration(self, project, id):
        with self._lock:
            found = self._migrations.get((project, id))
            return found.model_copy(deep=True) if found else None

    def start_migration(self, run):
        with self._lock:
            previous = self._migrations.setdefault(
                (run.project_id, run.id), run.model_copy(deep=True)
            )
            if (previous.manifest_key, previous.base_version, previous.source_revision) != (
                run.manifest_key,
                run.base_version,
                run.source_revision,
            ):
                raise IdentifierConflict("Migration ID already has another basis")
            return previous.model_copy(deep=True)

    def claim_migration(self, project, id):
        key = (project, id)
        with self._lock:
            if key not in self._migrations:
                raise IdentifierConflict("Migration not found")
            now = datetime.now(UTC)
            if (held := self._migration_claims.get(key)) and now - held[1] < MIGRATION_LEASE:
                raise IdentifierConflict("Another request is preparing this migration")
            token = uuid.uuid4().hex
            self._migration_claims[key] = (token, now)
            return token

    def renew_migration(self, project, id, token):
        key = (project, id)
        with self._lock:
            if (held := self._migration_claims.get(key)) is None or held[0] != token:
                raise IdentifierConflict("Migration lease changed")
            self._migration_claims[key] = (token, datetime.now(UTC))

    def save_migration(self, run, token):
        key = (run.project_id, run.id)
        with self._lock:
            current = self._migrations.get(key)
            held = self._migration_claims.get(key)
            if (
                current is None
                or current.revision != run.revision
                or held is None
                or held[0] != token
            ):
                raise IdentifierConflict("Migration changed")
            if (current.manifest_key, current.base_version, current.source_revision) != (
                run.manifest_key,
                run.base_version,
                run.source_revision,
            ):
                raise IdentifierConflict("Migration basis is immutable")
            updated = run.model_copy(update={"revision": run.revision + 1}, deep=True)
            self._migrations[key] = updated
            return updated.model_copy(deep=True)

    def release_migration(self, project, id, token):
        key = (project, id)
        with self._lock:
            if (held := self._migration_claims.get(key)) and held[0] == token:
                del self._migration_claims[key]
