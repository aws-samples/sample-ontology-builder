"""Check actual fitted detail, not just the seed-table recall."""

import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from retrieval_audit import audit, catalog_from_fit, requirement_present

from core.query.intent import catalog
from core.tests.test_linking import KNOWLEDGE


def test_fit_checks_exact_role_and_code_domain_not_just_tables():
    full = catalog(KNOWLEDGE)
    actual, _ = catalog_from_fit(KNOWLEDGE, {"dw.sales", "meta.codes"}, "한국 매출")
    requirement = {
        "kind": "code",
        "table": "dw.sales",
        "column": "country_cd",
        "domain": "C1",
        "value": "KR",
    }
    assert requirement_present(actual, full, requirement)
    incomplete = copy.deepcopy(actual)
    incomplete["code_lists"]["C1"].pop("KR")
    assert not requirement_present(incomplete, full, requirement)
    with pytest.raises(ValueError, match="domain"):
        requirement_present(actual, full, {**requirement, "domain": "other"})
    join = KNOWLEDGE.joins[0]
    role = {"kind": "join", "id": join.id}
    with_role, _ = catalog_from_fit(KNOWLEDGE, {"dw.sales", "dw.users"}, "매출")
    assert requirement_present(with_role, full, role)
    next(item for item in with_role["joins"] if item["id"] == join.id)["pairs"] = []
    assert not requirement_present(with_role, full, role)


def test_audit_reports_post_fit_misses_and_excludes_private_words():
    cases = [
        {
            "question": "외계어",
            "requirements": [{"kind": "metric", "id": "dw.events.logins"}],
            "model_tables": ["dw.events"],
        }
    ]
    result = audit(KNOWLEDGE, cases, most=1)
    rows = {row["retriever"]: row for row in result["rows"]}
    assert not rows["bm25"]["complete"]
    assert rows["model"]["complete"]
    assert rows["bm25+model"]["complete"]
    encoded = json.dumps(result, ensure_ascii=False)
    assert "외계어" not in encoded
    assert "dw.events" not in encoded
    assert "dw.events.logins" not in encoded


def test_missing_gold_and_invisible_recorded_picks_are_not_counted_as_successes():
    with pytest.raises(ValueError, match="explicit independent"):
        audit(KNOWLEDGE, [{"question": "매출", "requirements": []}])
    with pytest.raises(ValueError, match="unavailable"):
        audit(
            KNOWLEDGE,
            [
                {
                    "question": "매출",
                    "model_tables": ["private.table"],
                    "requirements": [{"kind": "table", "id": "dw.sales"}],
                }
            ],
        )


def test_literal_catalog_marker_in_customer_text_does_not_change_parsing():
    snapshot = KNOWLEDGE.model_copy(deep=True)
    snapshot.metrics[0].description = "A CATALOG marker and a newline\nCATALOG belong to the text"
    actual, _ = catalog_from_fit(snapshot, {"dw.sales"}, "매출")
    assert actual["metrics"]


def test_grouped_and_per_metric_alternatives_are_equivalent_but_missing_ones_are_not():
    snapshot = KNOWLEDGE.model_copy(deep=True)
    snapshot.metrics[1].name = snapshot.metrics[0].name
    full = catalog(snapshot)
    actual, _ = catalog_from_fit(snapshot, {"dw.sales", "dw.daily"}, "매출")
    required = {"kind": "metric", "id": snapshot.metrics[0].id}
    assert requirement_present(actual, full, required)
    next(m for m in actual["metrics"] if m["id"] == required["id"]).pop("alike")
    assert not requirement_present(actual, full, required)
