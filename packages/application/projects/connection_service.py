"""Starting, following and removing a managed JDBC connection (way B), for the API.

A person (the project's owner, over all its data: it makes infrastructure in the account)
picks a DB the discovery found, a secret, and agrees to each change the checklist asks
(core.sources.managed_connection.plan). The DB is looked up again here, never taken from
the request: what is connected, and what is changed, is what the account holds now. The
provisioner then makes the connection without waiting (minutes); the screen reads the
record. Once ready, the person picks its schemas and saves it as a source (sources.py);
removing that source removes the connection.
"""

import secrets
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Protocol

from pydantic import BaseModel, Field

from application.projects.managed_connections import (
    ConnectedDatabase,
    ConnectionNotFound,
    Consent,
    ManagedConnection,
    ManagedConnectionRepository,
)
from core.sources.managed_connection import Change, Database, Names, Plan, SecretCandidate, plan


class DiscoveryCall(Protocol):
    def databases(self) -> list[Database]: ...


class ProvisionerCall(Protocol):
    def secret(
        self, project_id: str, connection_id: str, username: str, encrypted_password: str
    ) -> None:
        """The new user's secret made from its password as CloudFront encrypted it: only the
        provisioner decrypts it. ConnectionRefused when it is no value CloudFront encrypted
        (`password_unreadable`): nothing is made."""
        ...

    def provision(self, project_id: str, connection_id: str) -> None: ...

    def remove(self, project_id: str, connection_id: str) -> None: ...


# A connection making with no step moved for this long is no longer being made: Athena's
# stack takes 2-4 minutes, the slowest step.
STALLED = timedelta(minutes=20)


class NewSecret(BaseModel):
    """A new DB user, by its name. Its password is in no JSON body: the start form carries
    it in a field CloudFront encrypts at the edge (field-level encryption), and only the
    provisioner decrypts it; a password said here is not read."""

    username: str = Field(min_length=1, max_length=128)


class Picked(BaseModel):
    """What the person chose: a DB by its identifier, the secret (one found, or a new DB
    user's), and the changes they agreed to."""

    kind: str
    identifier: str = Field(min_length=1, max_length=255)
    database: str = Field(default="", max_length=128)
    secret_arn: str = Field(default="", max_length=2048)
    new_secret: NewSecret | None = None
    consents: list[Change] = []


class ConnectionRefused(Exception):
    """A connection not started; `code` the screen says, `changes` those still to agree."""

    def __init__(self, code: str, changes: Sequence[Change] = ()) -> None:
        super().__init__(code)
        self.code, self.changes = code, list(changes)


def _same(a: Change, b: Change) -> bool:
    return (a.kind, a.target, a.service, a.port) == (b.kind, b.target, b.service, b.port)


class ConnectionService:
    def __init__(
        self,
        install: str,
        connections: ManagedConnectionRepository,
        discovery: DiscoveryCall,
        provisioner: ProvisionerCall,
    ) -> None:
        self._install = install
        self._connections = connections
        self._discovery = discovery
        self._provisioner = provisioner

    def databases(self) -> list[Database]:
        return self._discovery.databases()

    def _found(self, picked: Picked) -> Database:
        db = next(
            (
                d
                for d in self._discovery.databases()
                if d.kind == picked.kind and d.identifier == picked.identifier
            ),
            None,
        )
        if db is None:
            raise ConnectionRefused("db_not_found")
        return db

    def _secret(self, db: Database, picked: Picked) -> SecretCandidate | None:
        if picked.new_secret is not None:
            # Knoria's own, made with the connection: nothing of the customer's is read.
            prefix = Names(install=self._install, connection="0" * 8).prefix
            return SecretCandidate(arn="", name=f"{prefix}-new", origin="found")
        if not picked.secret_arn:
            return None
        listed = next((s for s in db.secrets if s.arn == picked.secret_arn), None)
        return listed or SecretCandidate(
            arn=picked.secret_arn, name=picked.secret_arn.rsplit(":", 1)[-1], origin="found"
        )

    def plan(self, picked: Picked) -> tuple[Database, Plan]:
        db = self._found(picked)
        prefix = Names(install=self._install, connection="0" * 8).prefix
        found = plan(db, self._secret(db, picked), connector_group=f"{prefix}-…", own_prefix=prefix)
        return db, found

    def start(
        self, project_id: str, user: str, picked: Picked, encrypted_password: str = ""
    ) -> ManagedConnection:
        """The connection begun: refused while a change it needs is not agreed to (the
        changes are said), or with no secret; else recorded, its secret made when a new
        one (from `encrypted_password`, the new user's password as CloudFront encrypted
        it: passed on, never read here), and the provisioner started. A password the
        provisioner cannot read refuses it, and the record goes: nothing was made."""
        db, found = self.plan(picked)
        secret = self._secret(db, picked)
        if secret is None or (picked.new_secret is not None and not encrypted_password):
            raise ConnectionRefused("no_secret")
        missing = [c for c in found.changes if not any(_same(c, a) for a in picked.consents)]
        if missing:
            raise ConnectionRefused("consent_needed", missing)
        now = datetime.now(UTC)
        agreed = [Consent(change=c, agreed_by=user, agreed_at=now) for c in found.changes]
        connection = ManagedConnection(
            id=secrets.token_hex(8),
            project_id=project_id,
            created_by=user,
            engine=db.engine,
            db=ConnectedDatabase(
                kind=db.kind,
                identifier=db.identifier,
                host=db.host,
                port=db.port,
                database=picked.database or db.database,
                vpc=db.network.vpc,
                security_groups=db.security_groups,
            ),
            secret_arn=secret.arn,
            secret_kms_key=secret.kms_key_id or "",
            subnet=found.subnet,
            availability_zone=found.availability_zone,
            consents=agreed,
        )
        if not connection.db.database:
            raise ConnectionRefused("no_database")
        self._connections.put(connection)
        if picked.new_secret is not None:
            try:
                self._provisioner.secret(
                    project_id, connection.id, picked.new_secret.username, encrypted_password
                )
            except ConnectionRefused:
                self._connections.delete(project_id, connection.id)
                raise
        self._provisioner.provision(project_id, connection.id)
        return self.get(project_id, connection.id)

    def get(self, project_id: str, connection_id: str) -> ManagedConnection:
        """The connection as it stands (_as_it_stands)."""
        found = self._connections.get(project_id, connection_id)
        if found is None:
            raise ConnectionNotFound(connection_id)
        return _as_it_stands(found)

    def list(self, project_id: str) -> list[ManagedConnection]:
        return [_as_it_stands(c) for c in self._connections.list(project_id)]

    def removable(self, connection: ManagedConnection) -> bool:
        """Whether its removal may start now: it is not gone, and nothing is making or
        removing it. A removal that stopped with something left (the connector's group,
        held by an ENI the deleted Lambda leaves for an hour or more) has not moved for
        STALLED, and is started again: it takes up from what the record still holds."""
        if connection.status == "deleted":
            return False
        if connection.status in ("provisioning", "deleting"):
            return datetime.now(UTC) - connection.moved() > STALLED
        return True

    def attach(self, project_id: str, connection_id: str, source_id: str) -> ManagedConnection:
        """The ready connection saved as `source_id`: removed with that source."""
        found = self.get(project_id, connection_id)
        if found.status != "ready":
            raise ConnectionRefused("not_ready")
        if found.source_id and found.source_id != source_id:
            raise ConnectionRefused("in_use")
        found.source_id = source_id
        self._connections.put(found)
        return found

    def remove(self, project_id: str, connection_id: str, *, by_source: bool = False) -> None:
        """What it made removed (without waiting). One saved as a source goes with its
        source only: removed here, the source would read a catalog that is gone."""
        found = self.get(project_id, connection_id)
        if found.source_id and not by_source:
            raise ConnectionRefused("in_use")
        if found.status == "deleted":
            return
        self._provisioner.remove(project_id, connection_id)

    def of_source(self, project_id: str, source_id: str) -> ManagedConnection | None:
        return next((c for c in self.list(project_id) if c.source_id == source_id), None)


def _as_it_stands(found: ManagedConnection) -> ManagedConnection:
    """One making that has not moved for STALLED (its function failed before it wrote a
    step, or was cut off) is said failed, so the screen stops waiting and offers to
    remove it."""
    if found.status == "provisioning" and datetime.now(UTC) - found.moved() > STALLED:
        found.status, found.error = "failed", found.error or "stalled"
    return found
