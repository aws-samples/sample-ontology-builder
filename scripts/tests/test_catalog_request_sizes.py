"""Catalog size measurements are offline and never rewrite source identities."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from catalog_request_sizes import measure, rendered, transform

from core.knowledge.model import KnowledgeSnapshot


def test_compaction_preserves_strings_and_real_join_ids():
    path = Path(__file__).parent / "fixtures/review_prompt_ab/snapshot.json"
    snapshot = KnowledgeSnapshot.model_validate_json(path.read_text())
    body = {
        "joins": [
            {
                "id": "real-identifier",
                "child": "a",
                "parent": "b",
                "pairs": [["x", "id"]],
            }
        ],
        "text": "keep  two spaces : and commas, 그대로",
    }
    before = json.dumps(body, ensure_ascii=False)
    compact = rendered(snapshot, transform(body, "compact_object"), "compact_object")
    encoded = next(
        part["text"][8:]
        for part in compact["system"]
        if part.get("text", "").startswith("CATALOG ")
    )
    assert json.loads(encoded) == body
    assert json.dumps(body, ensure_ascii=False) == before
    assert json.loads(encoded)["joins"][0]["id"] == "real-identifier"


def test_measurement_reports_only_hashes_and_sizes():
    path = Path(__file__).parent / "fixtures/review_prompt_ab/snapshot.json"
    snapshot = KnowledgeSnapshot.model_validate_json(path.read_text())
    result = measure(snapshot)
    assert result["saved_bytes"] > 0
    assert result["current_fitted_request"]["within_context_budget"]
    assert snapshot.project_id not in json.dumps(result)
    assert all(table.id not in json.dumps(result) for table in snapshot.tables)
