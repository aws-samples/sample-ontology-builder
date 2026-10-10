"""Array-parent references from prepared JSON, submitted to normal join measurement."""

from collections.abc import Sequence

from application.artifacts import ArtifactStore
from application.projects.source_store import CsvConfig, CsvTable, Source
from core.analysis.link_relationships import Pair, Relationship
from core.analysis.profile import TableProfile
from core.sources.catalog import Catalog
from core.sources.json_files import PARENT_ID, ROW_ID, SOURCE_NAME_CHARS, JsonManifest

STRUCTURAL_COLUMNS = {
    "_record_id": "Generated JSON row key for nesting, not a business identifier.",
    "_parent_id": "Generated parent JSON row key, not a business identifier.",
    "_index": "Position in the source JSON array (zero based), not a business identifier.",
    "_value_kind": "Logical type of the source JSON array element.",
}


def annotated_catalog(
    catalog: Catalog, tables: Sequence[CsvTable], artifacts: ArtifactStore
) -> Catalog:
    """Keep original field paths in the immutable captured catalog, without changing Glue."""
    descriptions = {}
    manifests: dict[str, JsonManifest] = {}
    for table in tables:
        selection = table.json_input
        if selection is None or table.status != "ready":
            continue
        if selection.manifest_key not in manifests:
            manifests[selection.manifest_key] = JsonManifest.model_validate_json(
                artifacts.get_json(selection.manifest_key)
            )
        manifest = manifests[selection.manifest_key]
        prepared = next(t for t in manifest.tables if t.key == selection.table_key)
        descriptions[table.table_name] = {
            c.name: STRUCTURAL_COLUMNS.get(
                c.name, ("JSON path " + c.source_name)[:SOURCE_NAME_CHARS]
            )
            for c in prepared.spec.columns
        }
    return catalog.model_copy(
        update={
            "tables": [
                table.model_copy(
                    update={
                        "columns": [
                            column.model_copy(
                                update={
                                    "description": descriptions.get(table.name, {}).get(
                                        column.name, column.description
                                    ),
                                }
                            )
                            for column in table.columns
                        ],
                    }
                )
                for table in catalog.tables
            ],
        }
    )


def structural_links(
    source: Source, artifacts: ArtifactStore, profiles: Sequence[TableProfile]
) -> list[Relationship]:
    if not isinstance(source.config, CsvConfig):
        return []
    available = {
        f"{profile.database}.{profile.table}": {column.name for column in profile.columns}
        for profile in profiles
    }
    files: dict[tuple[str, str], list[CsvTable]] = {}
    for table in source.config.tables:
        if table.status == "ready" and table.json_input:
            files.setdefault((table.upload_id, table.json_input.manifest_key), []).append(table)
    result = []
    for (_, key), tables in files.items():
        manifest = JsonManifest.model_validate_json(artifacts.get_json(key))
        revision = manifest.revision()
        by_key = {table.json_input.table_key: table for table in tables if table.json_input}
        if any(table.json_input.revision != revision for table in tables if table.json_input):
            raise ValueError("JSON 관계의 변환 계획이 저장된 버전과 다릅니다.")
        for prepared in manifest.tables:
            if not prepared.parent or prepared.key not in by_key or prepared.parent not in by_key:
                continue
            child = f"{source.config.glue_database}.{by_key[prepared.key].table_name}"
            parent = f"{source.config.glue_database}.{by_key[prepared.parent].table_name}"
            if PARENT_ID not in available.get(child, set()) or ROW_ID not in available.get(
                parent, set()
            ):
                continue
            result.append(
                Relationship(
                    child_table=child,
                    parent_table=parent,
                    pairs=[Pair(child=PARENT_ID, parent=ROW_ID)],
                    evidence=[],
                )
            )
    return result
