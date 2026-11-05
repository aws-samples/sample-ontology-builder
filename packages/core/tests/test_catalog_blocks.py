"""Catalog compaction preserves its JSON values, prose, and cache boundaries."""

import json

import pytest

from core.query.catalog_blocks import compact_catalog_blocks
from core.query.execution_policy import ExecutionPolicy, using_policy
from core.query.trim import Fitted


@pytest.mark.parametrize("prefix", ["CATALOG ", "LINKED: preserve this prose.\nCATALOG "])
def test_compaction_keeps_all_json_values_and_the_input_unmodified(prefix):
    catalog = {
        "tables": [{"id": "table with spaces", "description": 'CATALOG {"nested": "text"}\nline'}],
        "joins": [
            {
                "id": "long-actual-join-id",
                "child": "one",
                "parent": "two",
                "pairs": [["key", "id"]],
                "parent_conditions": [["kind", "value with spaces"]],
            }
        ],
    }
    original = [
        {"text": prefix + json.dumps(catalog, ensure_ascii=False)},
        {"cachePoint": {"type": "default"}},
        {"text": "A later instruction must stay unchanged."},
    ]
    before = json.dumps(original)
    packed = compact_catalog_blocks(original)
    assert json.dumps(original) == before
    assert packed[1:] == original[1:]
    assert packed[0]["text"].startswith(prefix)
    assert json.loads(packed[0]["text"][len(prefix) :]) == catalog
    assert len(packed[0]["text"]) < len(original[0]["text"])


def test_stable_cache_splitting_does_not_restore_catalog_whitespace():
    catalog = {
        "tables": [{"id": "t", "newest_data": {"day": "2026-11-05"}, "columns": []}],
        "joins": [{"id": "original-id", "child": "t", "parent": "p", "pairs": [["x", "id"]]}],
    }
    with using_policy(ExecutionPolicy(cache="stable")):
        original = Fitted("CATALOG " + json.dumps(catalog)).blocks()
    packed = compact_catalog_blocks(original)
    assert packed[1:] == original[1:]
    before = json.loads(original[0]["text"].removeprefix("CATALOG "))
    after = json.loads(packed[0]["text"].removeprefix("CATALOG "))
    assert before == after
    assert after["joins"][0]["id"] == "original-id"
    assert "CURRENT CATALOG DATA" in packed[-1]["text"]
    assert len(packed[0]["text"]) < len(original[0]["text"])


def test_unrecognized_or_incomplete_blocks_are_left_alone():
    blocks = [
        {"text": 'Prose mentioning CATALOG {"tables": []}'},
        {"text": 'CATALOG {"tables": ['},
        {"text": "CATALOG []"},
        {"text": 'CATALOG {"other": "value"}'},
        {"cachePoint": {"type": "default"}},
    ]
    assert compact_catalog_blocks(blocks) == blocks
