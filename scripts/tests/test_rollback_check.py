"""scripts/rollback_check.py: the question it stores is answered by the plan compiler on the
answer path (the only compiler), with its columns and notes, for the
release read back to read as stored."""

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import mapping_format
    import older_layouts
    import rollback_check
    from knowledge_schema import MODEL, OLD_MODEL, readable
finally:
    sys.path.pop(0)


def test_the_question_it_stores_is_answered_by_the_plan_with_its_columns():
    planned = rollback_check._plan_answered()
    assert planned.status == "answered" and planned.engine == "queryspec"
    assert planned.columns[0] == "국가" and planned.columns[-1] == "매출"


def test_legacy_invalid_comparisons_do_not_block_restore(monkeypatch):
    from moto import mock_aws

    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    with mock_aws():
        rollback_check._create()
        receipt = rollback_check._reference_restore_fixture()
        read = dict(rollback_check._reads({"codes": [], "reference_restore": receipt}))[
            "legacy comparison version restored"
        ]
        assert "clean restored version active" in read()


def test_the_definitions_stored_say_what_their_readings_leave_out(monkeypatch):
    """Without one, a release that could not read those fields passed the check."""
    from moto import mock_aws

    from adapters.persistence.expansion_store import DynamoExpansionRepository
    from application.knowledge.document_definitions import pending

    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    with mock_aws():
        rollback_check._create()
        written = rollback_check._document_definition_fixture()
        records = DynamoExpansionRepository(rollback_check.TABLE)
        held = {d.candidate_id: d for d in pending(records, written["project"])}
        whole, partly = held[written["read_whole"]], held[written["read_in_part"]]
        assert whole.structure["left_out"] and whole.partial is None
        assert partly.partial["left_out"] and partly.structure is None
        read = dict(rollback_check._reads({"codes": [], "document_definitions": written}))[
            "document definitions: candidates and card"
        ]
        assert "source candidate" in read()


@pytest.mark.parametrize("shell_bucket", ["", "unrelated-live-bucket"])
def test_source_reader_uses_the_fixture_bucket_regardless_of_shell_settings(
    monkeypatch, shell_bucket
):
    from moto import mock_aws

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.source_store import DynamoSourceRepository
    from application.projects.source_store import CsvConfig, CsvTable, Source
    from core.sources.csv_files import CsvColumn, CsvTableSpec

    for key in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("KNORIA_ARTIFACT_BUCKET", shell_bucket)
    monkeypatch.setenv("KNORIA_SOURCE_MANIFEST_WRITES", "1")
    with mock_aws():
        rollback_check._create()
        source = Source(
            id=rollback_check.SOURCE,
            project_id=rollback_check.PROJECT,
            name="Fixture source",
            kind="csv_upload",
            created_at=rollback_check.AT,
            updated_at=rollback_check.AT,
            config=CsvConfig(
                glue_database="knoria_fixture",
                tables=[
                    CsvTable(
                        table_name="rows",
                        upload_id="upload",
                        file_name="rows.csv",
                        encoding="utf-8",
                        delimiter=",",
                        status="ready",
                        spec=CsvTableSpec(
                            table_name="rows", columns=[CsvColumn(name="id", type="string")]
                        ),
                    )
                ],
            ),
        )
        DynamoSourceRepository(
            rollback_check.TABLE,
            artifacts=S3ArtifactStore(rollback_check.BUCKET),
            artifact_bucket=rollback_check.BUCKET,
            manifest_writes=True,
        ).put_new(source)
        read = dict(rollback_check._reads({"codes": []}))["source"]
        assert read() == ""


def test_the_other_tree_s_sources_are_found_in_each_layout(tmp_path):
    """A release from before the apps moved (packages/api/src), one after it
    (packages/apps/api/src) and one after core became its folder (packages/core, found from
    packages/) each put knoria_api and core on the path; the older core is read as `core`."""
    first, apps, flat = tmp_path / "first", tmp_path / "apps", tmp_path / "flat"
    for folder in ("packages/core/src/knoria_core", "packages/api/src", "packages/steward/src"):
        (first / folder).mkdir(parents=True)
    for folder in ("packages/core/src/knoria_core", "packages/apps/api/src"):
        (apps / folder).mkdir(parents=True)
    for folder in ("packages/core", "packages/apps/api/src", "packages/apps/web/src"):
        (flat / folder).mkdir(parents=True)
    (flat / "packages/core/__init__.py").write_text("")
    assert rollback_check.source_paths(first) == [
        str(first / f"packages/{name}/src") for name in ("api", "core", "steward")
    ]
    assert rollback_check.source_paths(apps) == [
        str(apps / "packages/apps/api/src"),
        str(apps / "packages/core/src"),
    ]
    found = rollback_check.source_paths(flat)
    assert str(flat / "packages") in found and str(flat / "packages/apps/api/src") in found
    assert older_layouts.missing_in(first) == {"core", "application", "adapters"}
    assert older_layouts.missing_in(apps) == {"core", "application", "adapters"}
    assert older_layouts.missing_in(flat) == {"application", "adapters"}


def test_the_mapping_form_is_read_in_either_layout_of_core(tmp_path):
    for name, rows in (("flat", mapping_format.ROWS), ("older", mapping_format.OLD_ROWS)):
        tree = tmp_path / name
        (tree / rows).parent.mkdir(parents=True)
        (tree / rows).write_text("MAPPING_FORMAT = 3\nREADS_MAPPING_FORMATS = (2, 3)\n")
        assert mapping_format.written(tree) == 3 and mapping_format.readable(tree) == (2, 3)


def test_source_context_requires_a_declared_knowledge_reader(tmp_path):
    assert readable(tmp_path) == 1
    for name, location in [("flat", MODEL), ("older", OLD_MODEL)]:
        tree = tmp_path / name
        file = tree / location
        file.parent.mkdir(parents=True)
        file.write_text("SNAPSHOT_SCHEMA = 2\n")
        assert readable(tree) == 2


def test_an_older_name_is_found_for_each_library_the_tree_misses():
    every = {"core", "application", "adapters"}
    assert older_layouts.older("core.query.plan", every) == "knoria_core.query.plan"
    assert older_layouts.older("core.query.plan", {"application"}) == "core.query.plan"
    question_store = "application.questions.question_store"
    assert older_layouts.older(question_store, every) == "knoria_api.question_store"
    assert older_layouts.older(question_store, set()) == question_store
    assert older_layouts.older("application.questions", every) is None  # a package of them


def test_an_older_tree_s_modules_are_read_under_this_tree_s_names(tmp_path, monkeypatch):
    """The reader imports application.questions.question_store; a tree before the move has
    it as knoria_api.question_store, the same module object; a name the table does not
    know is refused rather than read from this tree."""
    src = tmp_path / "packages/apps/api/src/knoria_api"
    src.mkdir(parents=True)
    (src / "__init__.py").write_text("")
    (src / "question_store.py").write_text("class Question:\n    pass\n")
    monkeypatch.syspath_prepend(str(src.parent))
    finder = older_layouts._Alias({"application"})
    monkeypatch.setattr(sys, "meta_path", [finder, *sys.meta_path])
    # Restore modules first imported from the old tree too, including its
    # package roots when no current API modules had been imported yet.
    with patch.dict(sys.modules):
        for name in [m for m in sys.modules if m.split(".")[0] in ("application", "knoria_api")]:
            del sys.modules[name]
        import knoria_api.question_store as old
        from application.questions.question_store import Question

        assert Question is old.Question
        with pytest.raises(ModuleNotFoundError):
            import application.questions.not_moved  # noqa: F401


def test_a_module_a_present_library_does_not_have_yet_is_read_where_the_tree_has_it(tmp_path):
    """A tree from before core's AWS calls moved has adapters, but not
    adapters.warehouse.athena: its run_query is core.analysis.athena's there."""
    (tmp_path / "packages/adapters/warehouse").mkdir(parents=True)
    for folder in ("core", "core/analysis", "adapters", "adapters/warehouse"):
        (tmp_path / "packages" / folder / "__init__.py").parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "packages" / folder / "__init__.py").write_text("")
    (tmp_path / "packages/core/analysis/athena.py").write_text("")
    missing = older_layouts.missing_in(tmp_path)
    assert missing == {"application"}

    def has(name):
        return older_layouts.holds(tmp_path, name)

    assert older_layouts.older("adapters.warehouse.athena", missing, has) == "core.analysis.athena"
    assert older_layouts.older("adapters.warehouse", missing, has) == "adapters.warehouse"
    assert older_layouts.older("core.analysis.athena", missing, has) == "core.analysis.athena"
