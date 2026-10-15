"""Frozen benchmark inputs and comparison proof for identifier promotion."""

from datetime import date, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from application.knowledge.identifier_probe_failures import ProbeReadFailure
from core.analysis.profile import ident, literal
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.query.spec import QuerySpec

BOUNDED_TABLE_PROBES = 6


class TableProbe(BaseModel):
    """A frozen input bound. The executor resolves each version's table independently."""

    table: str
    source_id: str
    database: str
    name: str
    partition: dict[str, str] = Field(default_factory=dict)
    partition_types: dict[str, str] = Field(default_factory=dict)
    input_bytes: int = Field(ge=0)
    inventory_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    descriptor_digest: str = Field(default="", exclude_if=lambda value: not value)
    checked_at: AwareDatetime
    partition_selection: Literal["unpartitioned", "latest", "representative"] = "unpartitioned"

    def sql(self, snapshot: KnowledgeSnapshot) -> tuple[str, str]:
        table = snapshot.table(self.table)
        if (table.source_id, table.database, table.name) != (
            self.source_id,
            self.database,
            self.name,
        ):
            raise ValueError("The resolved table moved outside its reviewed physical input")
        if set(self.partition) != set(self.partition_types):
            raise ValueError("The probe must constrain every partition key")
        known_partitions = {column.name for column in table.columns if column.partition_key}
        if known_partitions and known_partitions != set(self.partition):
            raise ValueError("The probe omitted a known partition key")
        clauses = []
        for key, value in self.partition.items():
            kind = self.partition_types[key].lower()
            if kind in {"tinyint", "smallint", "int", "integer", "bigint"}:
                try:
                    number = int(value)
                except ValueError as error:
                    raise ValueError("Invalid integer partition value") from error
                expression = str(number)
            elif kind == "date":
                expression = "DATE " + literal(date.fromisoformat(value).isoformat())
            elif kind in {"string", "varchar", "char"} or kind.startswith(("varchar(", "char(")):
                expression = literal(value)
            else:
                raise ValueError(f"Unsupported partition type: {kind}")
            clauses.append(f"{ident(key)} = {expression}")
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        return table.id, f"SELECT * FROM {ident(table.database)}.{ident(table.name)}{where} LIMIT 1"


class BenchmarkCase(BaseModel):
    id: str
    title: str
    sql: str = ""
    spec: QuerySpec | None = None
    tables: list[str] = Field(default_factory=list)
    expected_digest: str = ""
    expected_reason: str = ""
    as_of: date | None = None
    probe: TableProbe | None = Field(default=None, exclude_if=lambda value: value is None)
    comparison: Literal["values", "columns_and_rows"] = Field(
        default="values", exclude_if=lambda value: value == "values"
    )

    @model_validator(mode="after")
    def probe_contract(self):
        if self.probe is not None and (self.sql or self.spec is not None):
            raise ValueError("A table probe cannot override its generated SQL")
        if self.probe is not None and (self.expected_digest or self.expected_reason):
            raise ValueError("A table probe requires equal columns and row counts")
        if self.comparison == "columns_and_rows" and self.probe is None:
            raise ValueError("Column/row comparison requires a bounded table probe")
        return self


class BenchmarkResult(BaseModel):
    case_id: str
    outcome: Literal[
        "equal",
        "expected_change",
        "preserved_failure",
        "changed",
        "unstable",
        "incomplete",
        "error",
    ]
    before: str = ""
    after: str = ""
    before_rows: int = 0
    after_rows: int = 0
    scanned_bytes: int = 0
    error: str = ""
    failures: list[ProbeReadFailure] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )

    @property
    def preserves_failure(self) -> bool:
        return (
            len(self.failures) == 3
            and [failure.phase for failure in self.failures] == ["base", "candidate", "base_again"]
            and all(failure.same_error(self.failures[0]) for failure in self.failures[1:])
        )

    @model_validator(mode="after")
    def failure_evidence(self):
        if self.outcome == "preserved_failure" and not self.preserves_failure:
            raise ValueError("Preserved failure needs three matching, ordered read failures")
        return self


class MigrationVerification(BaseModel):
    format: Literal[1, 2] = 1
    project_id: str
    manifest_id: str
    base_version: int
    candidate_version: int
    source_revision: int
    inventory_digest: str
    cases_digest: str
    by: str
    completed_at: datetime
    expires_at: datetime
    results: list[BenchmarkResult]
    uncovered_tables: list[str]
    cases: list[BenchmarkCase]

    @property
    def passed(self) -> bool:
        cases = {case.id: case for case in self.cases}
        return not self.uncovered_tables and all(
            result.outcome in {"equal", "expected_change"}
            or (
                self.format == 2
                and result.outcome == "preserved_failure"
                and result.preserves_failure
                and result.case_id in cases
                and cases[result.case_id].probe is not None
                and [failure.version for failure in result.failures]
                == [self.base_version, self.candidate_version, self.base_version]
            )
            for result in self.results
        )

    @property
    def key(self) -> str:
        digest = fingerprint(self.model_dump(mode="json"))
        return (
            f"projects/{self.project_id}/identifier-migrations/{self.manifest_id}/"
            f"verification-{digest}.json"
        )
