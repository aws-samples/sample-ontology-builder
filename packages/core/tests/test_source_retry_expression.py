import json

import pytest

from core.query.intent import InvalidSpec, _keep_measure_on_source_retry


@pytest.mark.parametrize("other_change", ["", "filters", "table", "label", "expression", "refusal"])
def test_source_retry_keeps_only_a_dropped_addend_when_every_other_field_matches(other_change):
    part = {"column": {"table": "inventory", "column": "price"}}
    full = {"left": part, "op": "+", "right": {"number": 4}}
    measure = {"table": "inventory", "label": "Total", "expression": full}
    original = {"answerable": True, "records_from": {"table": "inventory"}, "measures": [measure]}
    revised = {**original, "records_from": None, "measures": [{**measure, "expression": part}]}
    if other_change == "filters":
        revised["filters"] = [{"column": "active", "value": True}]
    elif other_change in ("table", "label"):
        revised["measures"][0][other_change] = "Different"
    elif other_change == "expression":
        revised["measures"][0]["expression"] = {"number": 9}
    elif other_change == "refusal":
        revised["answerable"] = False
    error = InvalidSpec(
        json.dumps(original), "Validation failed:\n- (root): record_source_forbidden"
    )
    got = _keep_measure_on_source_retry(revised, (None, error))
    if other_change:
        assert got is revised
    else:
        assert got == {**original, "records_from": None}
