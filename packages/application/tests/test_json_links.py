import io
import json
from datetime import UTC, datetime

from application.artifacts import InMemoryArtifactStore
from application.projects.json_links import annotated_catalog, structural_links
from application.projects.source_store import CsvTable, FileConfig, Source
from core.analysis.profile import ColumnProfile, TableProfile
from core.sources.catalog import Catalog, Column, Table
from core.sources.json_files import JsonImport, prepare_json


def test_structural_candidates_and_descriptions_use_the_right_file_after_table_renaming():
    artifacts = InMemoryArtifactStore()
    tables = []
    profiles = []
    catalog_tables = []
    for number in (1, 2):
        manifest = prepare_json(
            io.BytesIO(b'[{"name":"one","items":[3]}]'),
            "records.json",
            f"upload-{number}",
            lambda _key, _row: None,
        )
        key = f"manifest-{number}"
        artifacts.put_json(key, manifest.model_dump_json())
        for index, prepared in enumerate(manifest.tables):
            name = f"file{number}_{'parent' if index == 0 else 'child'}"
            spec = prepared.spec.model_copy(update={"table_name": name})
            tables.append(
                CsvTable(
                    table_name=name,
                    upload_id=f"upload-{number}",
                    file_name="records.json",
                    spec=spec,
                    encoding="utf-8",
                    delimiter="",
                    status="ready",
                    json_input=JsonImport(
                        table_key=prepared.key,
                        revision=manifest.revision(),
                        manifest_key=key,
                        prepared_prefix=f"json-prepared/project/{number}/",
                    ),
                )
            )
            profiles.append(
                TableProfile(
                    database="db",
                    table=name,
                    status="profiled",
                    sample_rows=prepared.rows,
                    columns=[
                        ColumnProfile(
                            name=column.name,
                            type=column.type,
                            non_null=0,
                            distinct=0,
                            values_complete=True,
                            values=[],
                        )
                        for column in spec.columns
                    ],
                )
            )
            catalog_tables.append(
                Table(
                    database="db",
                    name=name,
                    columns=[Column(name=c.name, type=c.type) for c in spec.columns],
                )
            )
    now = datetime.now(UTC)
    source = Source(
        id="source-files",
        project_id="project-files",
        name="files",
        kind="file_upload",
        config=FileConfig(format_version=1, glue_database="db", tables=tables),
        created_at=now,
        updated_at=now,
    )
    pairs = structural_links(source, artifacts, profiles)
    assert {(r.child_table, r.parent_table) for r in pairs} == {
        ("db.file1_child", "db.file1_parent"),
        ("db.file2_child", "db.file2_parent"),
    }
    assert all(r.status == "unmeasured" for r in pairs)
    catalog = annotated_catalog(
        Catalog(captured_at=now, databases=["db"], tables=catalog_tables),
        tables,
        artifacts,
    )
    columns = {c.name: c.description for c in catalog.tables[0].columns}
    assert "not a business identifier" in columns["_record_id"]
    assert columns["name"] == 'JSON path ["name"]'


def test_a_long_json_path_is_cut_in_the_catalog_description():
    artifacts = InMemoryArtifactStore()
    deep: dict = {"leaf": 1}
    for level in range(8):
        deep = {f"{level}" + "k" * 900: deep}
    manifest = prepare_json(
        io.BytesIO(json.dumps([deep]).encode()), "deep.json", "upload-deep", lambda *_: None
    )
    artifacts.put_json("manifest-deep", manifest.model_dump_json())
    [prepared] = manifest.tables
    table = CsvTable(
        table_name="deep",
        upload_id="upload-deep",
        file_name="deep.json",
        spec=prepared.spec,
        encoding="utf-8",
        delimiter="",
        status="ready",
        json_input=JsonImport(
            table_key=prepared.key,
            revision=manifest.revision(),
            manifest_key="manifest-deep",
            prepared_prefix="json-prepared/project/deep/",
        ),
    )
    catalog = annotated_catalog(
        Catalog(
            captured_at=datetime.now(UTC),
            databases=["db"],
            tables=[
                Table(
                    database="db",
                    name="deep",
                    columns=[Column(name=c.name, type=c.type) for c in prepared.spec.columns],
                )
            ],
        ),
        [table],
        artifacts,
    )
    [description] = [c.description for c in catalog.tables[0].columns if c.name != "_record_id"]
    assert len(description) == 512 and description.startswith('JSON path ["7kkk')
