"""The plan shadow's lines, summed for the switch (knoria_ops.py shadow-report)."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
try:
    from knoria_ops import shadow_entries, shadow_summary
finally:
    sys.path.pop(0)


def line(**fields) -> str:
    entry = {
        "spec_hash": "s1",
        "phase1_sql": "a",
        "plan_sql": "a",
        "plan_code": None,
        "plan_field": None,
        "plan_error": None,
        "sql_equal": True,
        "shapes": ["single"],
        "ran": "phase1",
        **fields,
    }
    return json.dumps({"message": "plan.shadow " + json.dumps(entry)})


def test_the_shadow_lines_are_summed_by_shape_and_by_what_the_plan_did():
    lines = [
        line(),
        line(spec_hash="s2", plan_sql="b", sql_equal=False, shapes=["over"]),
        line(spec_hash="s3", plan_sql=None, plan_code="plan.unplanned", plan_field="funnel"),
        line(spec_hash="s4", plan_sql=None, plan_code="plan.crash", plan_error="KeyError"),
        line(spec_hash="s4", plan_sql=None, plan_code="plan.crash", plan_error="KeyError"),
        "an unrelated line",
    ]
    entries = shadow_entries(lines)
    assert len(entries) == 5
    text = "\n".join(shadow_summary(entries))
    assert "specs 4 (lines 5)" in text
    assert "single: 1 same SQL" in text
    assert "over: 1 other SQL" in text
    assert "unplanned funnel: 1" in text
    assert "crash KeyError: 1" in text
