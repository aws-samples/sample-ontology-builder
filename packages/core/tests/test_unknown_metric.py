"""An unknown metric id is refused; the model's retry is shown the real ids it overlaps."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query import PATH_DAY, SNAPSHOT, FakeModel, by_country, result_rows

from core.knowledge.model import MetricKnowledge
from core.query.answer import answer
from core.query.spec import Measure
from core.query.unknown_metric import near

A = "metric_c61d6c0740fa44f9b58c369a60fe19b0"
B = "metric_38f16d7f0fc745f9b09965e4cffc5e07"
BLEND = "metric_c61d6c0740fa44f9b09965e4cffc5e07"  # A's start, B's end


def metric(metric_id, label):
    return MetricKnowledge(
        id=metric_id,
        name=label,
        label=label,
        table="dw.sales",
        aggregation="sum",
        target_column="amt",
        filters=[],
        time_column=None,
    )


KNOWN = SNAPSHOT.model_copy(
    update={"metrics": [metric(A, "인터넷 매출"), metric(B, "리셀러 매출"), *SNAPSHOT.metrics]}
)


def test_a_blend_of_two_ids_names_both_by_how_much_each_shares():
    said = near(KNOWN, BLEND)
    # B shares 18 characters at the end, A 17 at the start: the longer run first.
    assert said.index(B) < said.index(A)
    assert "- " + A + ": 인터넷 매출" in said and "- " + B + ": 리셀러 매출" in said


def test_an_id_sharing_nothing_long_adds_nothing():
    assert near(KNOWN, "metric_ffffffffffffffffffffffffffffffff") == ""
    assert near(KNOWN, "metric_c61d6c0") == ""  # 7 shared: chance, not a copy


def test_the_retry_is_told_the_ids_and_the_person_is_told_only_the_refusal():
    wrong = by_country(measures=[Measure(metric=BLEND, label="매출")])
    model = FakeModel(wrong.model_dump(mode="json"))
    result = answer(
        "질문",
        KNOWN,
        client=model,
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=PATH_DAY,
    )
    assert len(model.calls) == 2
    retry = json.dumps(model.calls[1]["messages"], ensure_ascii=False)
    assert "[metric.unknown]" in retry and A in retry and B in retry
    shown = result.message + json.dumps(result.refusal.model_dump() if result.refusal else {})
    assert A not in shown and B not in shown
