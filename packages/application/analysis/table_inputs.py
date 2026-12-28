"""Run-scoped table inputs; legacy catalogs remain available to rollback readers."""

import hashlib
from collections.abc import Mapping, Sequence

from pydantic import BaseModel, Field

from application.analysis.analysis_store import AnalysisRun, run_prefix
from application.artifacts import ArtifactNotFound, ArtifactStore
from core.analysis.keys_held import HeldKeys
from core.analysis.link_relationships import Relationship
from core.sources.catalog import Catalog, Table


class TableInput(BaseModel):
    catalog_key: str
    context_revision: str | None
    table: Table
    relationships: list[Relationship] = Field(default_factory=list)
    neighbours: dict[str, Table] = Field(default_factory=dict)
    # Its columns that hold another table's keys though no name says so.
    held: list[HeldKeys] = Field(default_factory=list)


def key(run: AnalysisRun, phase: str, database: str, table: str) -> str:
    digest = hashlib.sha256((database + "\0" + table).encode()).hexdigest()
    return f"{run_prefix(run)}/table-inputs/{phase}/{digest}.json"


def read(
    artifacts: ArtifactStore, run: AnalysisRun, phase: str, database: str, table: str
) -> TableInput | None:
    try:
        stored = artifacts.get_json(key(run, phase, database, table))
    except ArtifactNotFound:
        return None
    value = TableInput.model_validate_json(stored)
    if value.catalog_key != run.catalog_key or value.context_revision != run.context_revision:
        return None
    if (value.table.database, value.table.name) != (database, table):
        raise ValueError("Table input belongs to another table")
    return value


def write(
    artifacts: ArtifactStore,
    run: AnalysisRun,
    phase: str,
    catalog: Catalog,
    relationships: list[Relationship] | None = None,
    held: Mapping[str, Sequence[HeldKeys]] | None = None,
) -> None:
    tables = {table.qualified_name: table for table in catalog.tables}
    relevant: dict[str, list[Relationship]] = {name: [] for name in tables}
    for relation in relationships or ():
        for name in dict.fromkeys((relation.child_table, relation.parent_table)):
            if name in relevant:
                relevant[name].append(relation)
    for name, table in tables.items():
        links = relevant[name]
        parents = [r.parent_table for r in links if r.status == "join" and r.child_table == name]
        children = [r.child_table for r in links if r.status == "join" and r.parent_table == name]
        neighbours = [other for other in dict.fromkeys([*parents, *children]) if other in tables][
            :3
        ]
        value = TableInput(
            catalog_key=run.catalog_key,
            context_revision=run.context_revision,
            table=table,
            relationships=links,
            neighbours={other: tables[other] for other in neighbours},
            held=[*(held or {}).get(name, ())],
        )
        artifacts.put_json(key(run, phase, table.database, table.name), value.model_dump_json())
