"""A QuerySpec request names generated ids by short aliases and its answer is read back
to the ids (query/prompt_aliases.py). Synthetic tables only; the model is a fake."""

import json
import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, MetricKnowledge, TableKnowledge
from core.query.intent import to_spec
from core.query.prompt_aliases import GENERATED, aliases

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel

ORDERS = "table_" + "a" * 32
SHOPS = "table_" + "b" * 32
REVENUE = "metric_" + "c" * 32


def table(id: str, name: str) -> TableKnowledge:
    return TableKnowledge(
        id=id, source_id="s", database="dw", name=name, role="event", label=name,
        columns=[
            ColumnKnowledge(name="id", type="string", role="identifier"),
            ColumnKnowledge(name="grade", type="string", role="dimension", values=["@T1", "A"]),
            ColumnKnowledge(name="amount", type="double", role="measure"),
        ],
    )  # fmt: skip


def known() -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[],
        identifier_format="scoped-v1",
        tables=[table(ORDERS, "orders"), table(SHOPS, "shops")], joins=[], code_domains=[],
        concepts=[], terms=[],
        metrics=[
            MetricKnowledge(
                id=REVENUE, name="revenue", label="매출", table=ORDERS, aggregation="sum",
                target_column="amount", time_column=None,
            )
        ],
    )  # fmt: skip


def test_ids_are_minted_by_kind_and_place_and_read_back():
    names = aliases(known())
    assert names.alias == {ORDERS: "@T0", SHOPS: "@T1", REVENUE: "@M0"}
    text = f"{ORDERS}.amount, {REVENUE} of {SHOPS}; table_{'d' * 32} is no item"
    assert names.mint(text) == f"@T0.amount, @M0 of @T1; table_{'d' * 32} is no item"
    answer = {
        "measures": [{"metric": "@M0", "table": "@T0"}],
        "filters": [{"table": "@T1", "column": "grade", "value": "@T1"}],
        "reason": "@T0 by @T9",
    }
    assert names.unmint(answer) == {
        "measures": [{"metric": REVENUE, "table": ORDERS}],
        # A value is the data's own word; an alias no item has is left as written.
        "filters": [{"table": SHOPS, "column": "grade", "value": "@T1"}],
        "reason": f"{ORDERS} by @T9",
    }


def test_a_readable_catalog_is_left_as_it_is():
    readable = known().model_copy(update={"identifier_format": None})
    assert aliases(readable).alias == {}


def test_the_request_holds_no_generated_id_and_the_spec_holds_the_ids():
    model = FakeModel(
        {
            "answerable": True,
            "records_from": None,
            "measures": [{"metric": "@M0", "label": "매출"}],
            "reason": "@M0 합계",
        }
    )
    spec, _ = to_spec("매출 합계", known(), model, "m", date(2026, 11, 18))
    request = json.dumps(
        {"system": model.calls[0]["system"], "messages": model.calls[0]["messages"]},
        ensure_ascii=False,
    )
    assert not GENERATED.search(request)
    assert "@T0" in request and "@M0" in request
    assert spec.measures[0].metric == REVENUE
    assert re.search(REVENUE, spec.reason or "")


def test_an_agent_s_calculation_is_sent_the_person_s_own_words():
    from core.query.service_choice import asked_by_person

    model = FakeModel({"answerable": True, "measures": [{"metric": "@M0", "label": "매출"}]})
    with asked_by_person("어제(2026-07-31) 매출"):
        to_spec("어제 매출", known(), model, "m", date(2026, 10, 14))
        to_spec("어제(2026-07-31) 매출", known(), model, "m", date(2026, 10, 14))
    first, same = (json.loads(c["messages"][-1]["content"][0]["text"]) for c in model.calls)
    assert first["person_said"]["words"] == "어제(2026-07-31) 매출"
    assert "person_said" not in same
