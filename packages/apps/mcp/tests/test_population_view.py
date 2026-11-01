from copy import deepcopy

import pytest
from mcp_contract.views import answer_view

POPULATION = {
    "kind": "related_records_only",
    "rows_from": {"id": "dw.uploads", "label": "Upload history"},
    "containing_records": {"id": "dw.devices", "label": "Device ledger"},
}


@pytest.mark.parametrize("rows", [[], [["d1", "APPROVED"]]])
def test_query_rows_never_become_claims_about_all_containing_records(rows):
    original = {
        "id": "q",
        "status": "answered",
        "answer": {
            "status": "answered",
            "columns": ["Device", "Status"],
            "rows": rows,
            "knowledge_version": 1,
            "read": {"population": POPULATION},
        },
    }
    before = deepcopy(original)
    found = answer_view("p", original)
    assert found["population"] == POPULATION
    assert found["total_rows"] == len(rows) and found["containing_record_total"] is None
    assert "not included" in found["population_notice"]
    assert "containing" in found["next_action"]
    if not rows:
        assert "not evidence" in found["row_count"]
    assert original == before


def test_withholding_hides_population_along_with_other_data():
    found = answer_view(
        "p",
        {
            "id": "q",
            "status": "answered",
            "withheld": "access.narrowed",
            "answer": {"read": {"population": POPULATION}, "rows": []},
        },
    )
    assert "population" not in found and "containing_record_total" not in found
