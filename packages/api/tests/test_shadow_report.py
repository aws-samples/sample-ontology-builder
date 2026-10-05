"""The plan shadow's lines, summed for the switch (knoria_ops.py shadow-report)."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
try:
    from knoria_ops import crash_records, shadow_entries, shadow_summary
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


def test_a_shape_is_switched_after_enough_of_its_specs_and_no_crash_of_any_shape():
    from knoria_ops import shadow_gate

    planned = [line(spec_hash=f"s{i}") for i in range(3)]
    refused = line(spec_hash="r", plan_sql=None, plan_code="window.anchor_self", shapes=[])
    text, ok = shadow_gate(shadow_entries([*planned, refused]), "single", 3)
    # None failing of n: the failure rate below 3/n at 95% (d5, 2026-10-03).
    assert ok and "failure rate below 100.0% at 95%" in text[0]
    text, ok = shadow_gate(shadow_entries(planned), "single", 4)
    assert not ok and "3 specs planned" in text[0]
    # A crash's shape is not known: one of any shape stops every switch.
    crash = line(spec_hash="c", plan_sql=None, plan_code="plan.crash", plan_error="PlanBug")
    text, ok = shadow_gate(shadow_entries([*planned, crash, refused]), "single", 3)
    assert not ok and "PlanBug 1" in text[1] and "window.anchor_self 1" in text[2]
    assert "failure rate" not in text[0]
    # A spec of two shapes is not one of the shape alone.
    both = line(spec_hash="b", shapes=["over", "single"])
    _, ok = shadow_gate(shadow_entries([*planned[:2], both]), "single", 3)
    assert not ok


def test_the_report_reads_lines_since_a_given_time(monkeypatch, capsys):
    import knoria_ops

    calls = {}

    class Logs:
        def get_paginator(self, _):
            class Pages:
                def paginate(self, **query):
                    calls.update(query)
                    return [{"events": [{"message": line()}]}]

            return Pages()

    monkeypatch.setattr(knoria_ops.boto3, "client", lambda name, **_: Logs())
    monkeypatch.setattr(knoria_ops, "deployed_log_group", lambda _: "group")
    monkeypatch.setattr(
        sys, "argv", ["knoria_ops", "shadow-report", "--since", "2026-10-02T17:59:29+00:00"]
    )
    knoria_ops.main()
    assert calls["startTime"] == 1790963969000
    assert "single: 1 same SQL" in capsys.readouterr().out


def test_each_crash_is_named_beside_the_question_that_keeps_its_record():
    """A plan.crash line holds its spec_hash alone; the spec is kept with the answer
    (Answer.plan_crash), and the report says which question keeps it, or that none does."""
    from types import SimpleNamespace as Q

    entries = shadow_entries(
        [line(spec_hash="h1", plan_code="plan.crash"), line(spec_hash="h2", plan_code="plan.crash")]
    )
    kept = Q(project_id="p", id="q1", answer=Q(plan_crash=Q(spec_hash="h1")))
    other = Q(project_id="p", id="q2", answer=Q(plan_crash=None))
    assert crash_records(entries, [kept, other, Q(project_id="p", id="q3", answer=None)]) == [
        "crash h1: p/q1",
        "crash h2: no stored record (answered before records were kept)",
    ]
