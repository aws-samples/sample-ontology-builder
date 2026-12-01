"""A JDBC connection Knoria made in its own account (way B): the record of what it made,
what the person agreed to, and how far it got (core.sources.managed_connection has the
names, the checklist and the grants).

The record is its own item beside the project's sources (`MANAGED_CONNECTION#<id>`), never
a field of a source: the source a connection is saved as is an ordinary athena_glue one
(external account mode, the connection's reader role and catalog) every release reads,
and an older release re-putting it would drop a field it did not know. Removing the
source, or the project, removes what the record says was made, and only that.
"""

from datetime import UTC, datetime
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from core.sources.managed_connection import Change, Engine

Status = Literal["provisioning", "ready", "failed", "deleting", "deleted"]
StepName = Literal[
    "security_group",
    "db_rule",
    "endpoints",
    "secret",
    "connector_role",
    "glue_connection",
    "catalog",
    "reader_role",
    "verify",
]
STEPS: tuple[StepName, ...] = (
    "security_group",
    "db_rule",
    "endpoints",
    "secret",
    "connector_role",
    "glue_connection",
    "catalog",
    "reader_role",
    "verify",
)
MadeKind = Literal[
    "security_group",
    "db_rule",
    "endpoint",
    "endpoint_rule",
    "secret",
    "connector_role",
    "glue_connection",
    "catalog",
    "reader_role",
]


class Consent(BaseModel):
    """A change the person agreed to, as it was shown to them."""

    change: Change
    agreed_by: str
    agreed_at: datetime


class Made(BaseModel):
    """One thing Knoria made in the account: deleted with the connection, and nothing else
    is. A DB group rule is the rule alone (its id), never the customer's group."""

    kind: MadeKind
    id: str  # its ARN, its id (sg-…, sgr-…, vpce-…) or its name
    detail: dict[str, str] = {}


class Step(BaseModel):
    name: StepName
    status: Literal["pending", "running", "done", "skipped", "failed", "undone"] = "pending"
    # A code the screen says (and its few words for an operator), never an AWS message.
    error: str = ""
    at: datetime | None = None


class ConnectedDatabase(BaseModel):
    kind: Literal["aurora", "rds", "redshift", "redshift-serverless"]
    identifier: str
    host: str
    port: int
    database: str
    vpc: str
    security_groups: list[str] = []


class ManagedConnection(BaseModel):
    format_version: Literal[1] = 1
    id: str
    project_id: str
    created_by: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    # When its making or removing last saved it (None: saved before this was kept).
    updated_at: datetime | None = None
    status: Status = "provisioning"
    engine: Engine
    db: ConnectedDatabase
    secret_arn: str = ""  # the secret the connector reads (its ARN; never its value)
    secret_kms_key: str = ""  # a customer key it is encrypted with, when one
    subnet: str
    availability_zone: str
    consents: list[Consent] = []
    made: list[Made] = []
    steps: list[Step] = Field(default_factory=lambda: [Step(name=n) for n in STEPS])
    # Once ready: the catalog's databases (schemas), for the person to pick from.
    databases: list[str] = []
    catalog: str = ""
    reader_role_arn: str = ""
    workgroup: str = ""
    output_location: str = ""
    source_id: str = ""
    error: str = ""

    def step(self, name: StepName) -> Step:
        return next(s for s in self.steps if s.name == name)

    def made_of(self, kind: MadeKind) -> list[Made]:
        return [m for m in self.made if m.kind == kind]

    def moved(self) -> datetime:
        """When it last moved: made, a step done, or saved by its making or removing."""
        return max(
            [self.created_at, *(s.at for s in self.steps if s.at)]
            + ([self.updated_at] if self.updated_at else [])
        )


class ConnectionNotFound(Exception):
    pass


class ManagedConnectionRepository(Protocol):
    def put(self, connection: ManagedConnection) -> None: ...

    def get(self, project_id: str, connection_id: str) -> ManagedConnection | None: ...

    def list(self, project_id: str) -> list[ManagedConnection]: ...

    def delete(self, project_id: str, connection_id: str) -> None: ...


class InMemoryManagedConnections:
    def __init__(self) -> None:
        self.items: dict[tuple[str, str], ManagedConnection] = {}

    def put(self, connection: ManagedConnection) -> None:
        self.items[(connection.project_id, connection.id)] = connection.model_copy(deep=True)

    def get(self, project_id: str, connection_id: str) -> ManagedConnection | None:
        found = self.items.get((project_id, connection_id))
        return found.model_copy(deep=True) if found else None

    def list(self, project_id: str) -> list[ManagedConnection]:
        return [c.model_copy(deep=True) for (p, _), c in self.items.items() if p == project_id]

    def delete(self, project_id: str, connection_id: str) -> None:
        self.items.pop((project_id, connection_id), None)
