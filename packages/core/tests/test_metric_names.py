"""The names the answering prompts read metrics by (knowledge/names.py)."""

import sys
from pathlib import Path

from knoria_core.knowledge.model import MetricKnowledge
from knoria_core.knowledge.names import metric_labels

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table


def metric(table_id: str, name: str, label: str, status: str = "valid") -> MetricKnowledge:
    return MetricKnowledge(
        id=f"{table_id}.{name}",
        table=table_id,
        name=name,
        label=label,
        aggregation="count",
        target_column=None,
        time_column=None,
        status=status,
    )


def test_metrics_sharing_a_label_are_shown_with_their_tables_and_the_rest_as_they_are():
    pays = table("s.pays", [column("n", "bigint", "measure")], label="결제 거래")
    daily = table(
        "s.daily", [column("n", "bigint", "measure")], role="snapshot", label="일별 사용자"
    )
    other = table("s.other", [column("n", "bigint", "measure")], label="일별 사용자")
    known = snapshot(
        [pays, daily, other],
        metrics=[
            metric("s.pays", "arppu", "ARPPU"),
            metric("s.daily", "arppu", "arppu "),
            metric("s.other", "arppu", "ARPPU"),
            metric("s.pays", "rows", "결제 건수"),
            metric("s.daily", "rows", "결제 건수", status="invalid"),
        ],
    )
    shown = metric_labels(known)
    assert shown["s.pays.arppu"] == "ARPPU · 결제 거래"
    # Two tables of one label: their names tell them apart.
    assert shown["s.daily.arppu"] == "arppu · 일별 사용자 (daily)"
    assert shown["s.other.arppu"] == "ARPPU · 일별 사용자 (other)"
    # One valid metric of its label (the other is not valid): its own label.
    assert shown["s.pays.rows"] == "결제 건수"


def test_the_answering_catalogs_show_metrics_of_one_label_apart():
    from knoria_core.query.direct import catalog as direct_catalog
    from knoria_core.query.intent import catalog as intent_catalog

    pays = table("s.pays", [column("n", "bigint", "measure")], label="결제 거래")
    daily = table(
        "s.daily", [column("n", "bigint", "measure")], role="snapshot", label="일별 사용자"
    )
    known = snapshot(
        [pays, daily],
        metrics=[metric("s.pays", "arppu", "ARPPU"), metric("s.daily", "arppu", "ARPPU")],
    )
    for listed in (intent_catalog(known)["metrics"], direct_catalog(known)["metrics"]):
        assert sorted(m["label"] for m in listed) == ["ARPPU · 결제 거래", "ARPPU · 일별 사용자"]
