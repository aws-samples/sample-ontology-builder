"""MCP roles describe the returned prefix, never a hidden column or preview result."""

import json

import pytest
from mcp_contract.views import answer_view


def question(columns, schema, rows=None):
    return {
        "id": "q",
        "status": "answered",
        "conversation_id": "c",
        "answer": {
            "status": "answered",
            "engine": "ontop",
            "columns": columns,
            "column_schema": schema,
            "rows": rows or [[str(i) for i in range(len(columns))]],
            "knowledge_version": 1,
        },
    }


def test_roles_are_kept_whole_when_the_columns_are_kept_whole():
    schema = {
        "version": 1,
        "columns": [
            {"role": "dimension"},
            {"role": "dimension_label", "of": 0},
            {"role": "measure"},
        ],
    }
    result = answer_view("p", question(["k", "name", "n"], schema))
    assert result["column_schema"] == schema
    assert result["columns"] == ["k", "name", "n"]
    assert result["rows"] == [["0", "1", "2"]]


def test_a_companions_parent_outside_the_40_column_prefix_is_not_exposed_or_repointed():
    roles = [{"role": "unknown"} for _ in range(42)]
    roles[0] = {"role": "dimension_label", "of": 41}
    roles[1] = {"role": "dimension"}
    roles[2] = {"role": "dimension_kind", "of": 1}
    roles[41] = {"role": "dimension"}
    result = answer_view(
        "p", question([f"c{i}" for i in range(42)], {"version": 1, "columns": roles})
    )
    assert len(result["columns"]) == len(result["column_schema"]["columns"]) == 40
    assert result["column_schema"]["columns"][0] == {"role": "unknown"}
    assert result["column_schema"]["columns"][2] == {"role": "dimension_kind", "of": 1}
    assert result["preview_clipped"] and result["truncated"]


@pytest.mark.parametrize(
    "schema",
    [
        None,
        {"version": 2, "columns": [{"role": "measure"}]},
        {"version": 1, "columns": []},
        {"version": 1, "columns": [{"role": "measure", "metric": "private"}]},
    ],
)
def test_missing_or_invalid_metadata_is_omitted_without_guessing_from_spec(schema):
    value = question(["n"], schema)
    value["answer"]["spec"] = {"measures": [{"label": "n", "aggregation": "count"}]}
    assert "column_schema" not in answer_view("p", value)


def test_wide_role_metadata_reserves_space_in_the_existing_row_budget():
    value = question(
        ["name"] * 40,
        {"version": 1, "columns": [{"role": "unknown"}] * 40},
        rows=[["x" * 500] * 40] * 5,
    )
    result = answer_view("p", value)
    assert result["next_offset"] is not None
    assert len(json.dumps(result).encode()) < 64_000
    assert len(result["column_schema"]["columns"]) == len(result["columns"]) == 40


def test_calculation_ready_does_not_publish_rows_or_roles_to_the_agent_early():
    value = {
        "id": "q",
        "status": "running",
        "conversation_id": "c",
        "calculation_preview": {
            "id": "preview",
            "revision": 2,
            "created_at": "2026-11-07T00:00:00Z",
            "expires_at": "2026-11-07T00:05:00Z",
            "answer": question(["n"], {"version": 1, "columns": [{"role": "measure"}]})["answer"],
        },
    }
    result = answer_view("p", value)
    assert result["calculation_ready"]["id"] == "preview"
    assert "column_schema" not in result and "rows" not in result
    assert "until it ends" in result["next_action"]
