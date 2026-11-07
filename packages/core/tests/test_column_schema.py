"""Roles describe outputs; values, display headers and old specs cannot create them."""

import pytest
from pydantic import ValidationError

from core.query.column_schema import (
    ColumnRole,
    ColumnSchema,
    project_schema,
    read_schema,
    unknown_schema,
)
from core.query.path import PathAnswer


def test_the_response_schema_requires_the_version_present_on_the_wire():
    schema = ColumnSchema.model_json_schema(mode="serialization")
    assert set(schema["required"]) == {"version", "columns"}
    assert "of" not in ColumnRole.model_json_schema(mode="serialization")["required"]


def schema():
    return ColumnSchema(
        columns=(
            ColumnRole(role="dimension"),
            ColumnRole(role="dimension_label", of=0),
            ColumnRole(role="measure"),
            ColumnRole(role="dimension_kind", of=0),
        )
    )


def test_wire_has_only_version_role_and_of():
    assert schema().model_dump(mode="json") == {
        "version": 1,
        "columns": [
            {"role": "dimension"},
            {"role": "dimension_label", "of": 0},
            {"role": "measure"},
            {"role": "dimension_kind", "of": 0},
        ],
    }


@pytest.mark.parametrize(
    "columns",
    [
        [{"role": "dimension_label"}],
        [{"role": "dimension_label", "of": True}],
        [{"role": "dimension_label", "of": 0.0}],
        [{"role": "dimension_label", "of": "0"}],
        [{"role": "dimension_label", "of": -1}],
        [{"role": "dimension_label", "of": 2}],
        [{"role": "dimension_label", "of": 0}],
        [{"role": "measure", "of": 0}],
        [{"role": "unknown", "of": 0}],
        [{"role": "dimension", "binding": "private"}],
        [{"role": "invented"}],
    ],
)
def test_producer_rejects_malformed_roles(columns):
    with pytest.raises(ValidationError):
        ColumnSchema(columns=columns)
    assert read_schema(["some header"], {"version": 1, "columns": columns}) is None


@pytest.mark.parametrize("version", [True, 1.0, "1", 2, None])
def test_unsupported_wire_version_does_not_become_v1(version):
    assert read_schema(["m"], {"version": version, "columns": [{"role": "measure"}]}) is None


def test_no_schema_or_incomplete_schema_is_not_reconstructed():
    assert read_schema(["sum", "name"], None) is None
    assert read_schema(["m"], {"columns": [{"role": "measure"}]}) is None
    assert read_schema(["m"], schema()) is None
    assert read_schema(["a", "b", "c", "d"], schema()) == schema()


def test_projection_remaps_relations_and_drops_dangling_parents():
    changed = project_schema(schema(), [2, 3, 0, 1])
    assert changed == ColumnSchema(
        columns=(
            ColumnRole(role="measure"),
            ColumnRole(role="dimension_kind", of=2),
            ColumnRole(role="dimension"),
            ColumnRole(role="dimension_label", of=2),
        )
    )
    assert project_schema(schema(), [1, 2, 3]) == ColumnSchema(
        columns=(
            ColumnRole(role="unknown"),
            ColumnRole(role="measure"),
            ColumnRole(role="unknown"),
        )
    )
    assert project_schema(schema(), []) == ColumnSchema(columns=())
    assert project_schema(None, [0]) is None


@pytest.mark.parametrize("indices", [[0, 0], [-1], [4], [True], [1.0]])
def test_invalid_projection_is_unavailable(indices):
    assert project_schema(schema(), indices) is None


def test_model_copy_cannot_smuggle_invalid_metadata_past_reader():
    broken = schema().model_copy(update={"version": 2})
    assert read_schema(["a", "b", "c", "d"], broken) is None
    assert project_schema(broken, [0]) is None
    broken = schema().model_copy(update={"columns": None})
    assert read_schema([], broken) is None
    assert project_schema(broken, [0]) is None


def test_unknown_is_explicit_and_does_not_depend_on_values():
    assert unknown_schema(2).model_dump(mode="json") == {
        "version": 1,
        "columns": [{"role": "unknown"}, {"role": "unknown"}],
    }
    with pytest.raises(ValueError):
        unknown_schema(True)


def test_path_reader_isolates_schema_and_preserves_existing_answer():
    answer = PathAnswer(
        status="answered",
        columns=["anything"],
        rows=[["42"]],
        column_schema={"version": 99, "columns": []},
    )
    assert answer.rows == [["42"]] and answer.column_schema is None
    assert "column_schema" not in answer.model_dump(mode="json")


def test_path_copy_clears_stale_schema_but_keeps_row_only_changes():
    original = PathAnswer(
        status="answered",
        columns=["key", "name", "value", "kind"],
        rows=[["a", "A", "42", "entity"]],
        column_schema=schema(),
    )
    assert original.model_copy(update={"rows": []}).column_schema == schema()
    assert original.model_copy(update={"sql": "SELECT other"}).column_schema is None
    assert original.model_copy(update={"columns": ["different"]}).column_schema is None
    assert original.model_copy(update={"status": "failed"}).column_schema is None
    projected = original.model_copy(
        update={"columns": ["value"], "column_schema": project_schema(schema(), [2])}
    )
    assert projected.column_schema == ColumnSchema(columns=(ColumnRole(role="measure"),))
