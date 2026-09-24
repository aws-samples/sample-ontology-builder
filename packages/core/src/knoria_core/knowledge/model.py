"""One immutable snapshot of a project's knowledge.

The query engine reads it as JSON; the same content is published as RDF (SKOS
concepts, an R2RML mapping, metric definitions) for the graph and for Ontop.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from knoria_core.analysis.interpret import Aggregation, ColumnRole, Filter, TableRole


class ColumnKnowledge(BaseModel):
    name: str
    type: str
    label: str = ""
    description: str = ""
    source_description: str = ""
    role: ColumnRole = "other"
    synonyms: list[str] = []
    unit: str | None = None
    no_value_marker: str | None = None
    partition_key: bool = False
    # A code column: the values it holds and their names come from this domain.
    code_domain: str | None = None
    # Rows holding this value are left out of every figure from the table (a flag for
    # excluded or test users). `excluded_rows`: how many the newest partition holds.
    excludes_rows_when: str | None = None
    excluded_rows: int | None = None
    # An exclusion the analysis proposed but the checks did not apply (a reference table,
    # or too many rows to be a flag for exceptions); it waits for approval.
    proposed_exclusion: str | None = None
    # Values seen in the profile sample, most frequent first, for a column with few of
    # them. Lets a question's words ("모바일") meet the stored values ("MOBILE").
    values: list[str] = []


class TableKnowledge(BaseModel):
    id: str  # database.table
    source_id: str
    database: str
    name: str
    label: str = ""
    description: str = ""
    role: TableRole = "other"
    grain: str = ""
    grain_columns: list[str] = []
    # Pinned in queries unless a question names a period: the newest value.
    temporal_partition_keys: list[str] = []
    latest_partition: dict[str, str] = {}
    # Rows in the newest partition (or the table), as profiled.
    rows: int | None = None
    columns: list[ColumnKnowledge]
    # What identifies one row: the grain plus the temporal partition keys. It names the
    # row in RDF, so it must be unique; `key_verified` says it was counted to be.
    key_columns: list[str] = []
    key_verified: bool = False


class JoinKnowledge(BaseModel):
    id: str
    child_table: str
    parent_table: str
    pairs: list[tuple[str, str]]  # (child column, parent column)
    parent_conditions: list[tuple[str, str]] = []  # (column, value)
    cardinality: Literal["N:1", "1:1"]
    inner_safe: bool
    # Share of child rows that found their parent, as measured.
    coverage: float | None = None


class CodeDomain(BaseModel):
    id: str
    table: str
    code_column: str
    label_column: str | None
    conditions: list[tuple[str, str]] = []
    # Codes and their names, when the dictionary is small enough to carry.
    values: dict[str, str] = {}


class Concept(BaseModel):
    name: str
    label: str
    synonyms: list[str] = []
    # table.column references that identify one instance.
    identifiers: list[str] = []


class MetricKnowledge(BaseModel):
    id: str  # table.metric_name
    name: str
    label: str
    description: str = ""
    synonyms: list[str] = []
    table: str
    aggregation: Aggregation
    target_column: str | None
    filters: list[Filter] = []
    time_column: str | None
    unknowns: list[str] = []
    status: Literal["valid", "invalid"] = "valid"
    problems: list[str] = []
    # A later analysis defined this metric differently; published definitions change
    # only by approval, so the new one waits here.
    proposed: MetricKnowledge | None = None


class KnowledgeSnapshot(BaseModel):
    project_id: str
    version: int
    created_at: datetime
    analysis_runs: list[str]
    tables: list[TableKnowledge]
    joins: list[JoinKnowledge]
    code_domains: list[CodeDomain]
    concepts: list[Concept]
    metrics: list[MetricKnowledge]

    def table(self, table_id: str) -> TableKnowledge:
        return next(t for t in self.tables if t.id == table_id)
