from datetime import UTC, datetime

from knoria_core.analysis.interpret import Filter
from knoria_core.knowledge.merge import replace_source
from knoria_core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)

SALES = TableKnowledge(
    id="dw.sales",
    source_id="s1",
    database="dw",
    name="sales",
    columns=[ColumnKnowledge(name="amt", type="double"), ColumnKnowledge(name="yn", type="string")],
)


def revenue(**changes) -> MetricKnowledge:
    fields = {
        "id": "dw.sales.revenue",
        "name": "revenue",
        "label": "매출",
        "table": "dw.sales",
        "aggregation": "sum",
        "target_column": "amt",
        "filters": [Filter(column="yn", op="=", value="N")],
        "time_column": None,
    }
    return MetricKnowledge(**(fields | changes))


def snapshot(version: int, *metrics: MetricKnowledge) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p",
        version=version,
        created_at=datetime.now(UTC),
        analysis_runs=[f"run{version}"],
        tables=[SALES],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=list(metrics),
    )


def test_a_reanalysis_proposes_but_does_not_redefine_a_published_metric():
    unfiltered = revenue(filters=[])
    new_metric = revenue(id="dw.sales.rows", name="rows", aggregation="count", target_column=None)
    merged = replace_source(snapshot(1, revenue()), snapshot(2, unfiltered, new_metric), "s1")
    by_id = {m.id: m for m in merged.metrics}
    assert by_id["dw.sales.revenue"].filters == revenue().filters
    assert by_id["dw.sales.revenue"].proposed == unfiltered
    assert "dw.sales.rows" in by_id


def test_a_published_metric_survives_an_analysis_that_forgot_it():
    merged = replace_source(snapshot(1, revenue()), snapshot(2), "s1")
    assert [m.id for m in merged.metrics] == ["dw.sales.revenue"]
    assert merged.metrics[0].proposed is None


def test_an_invalid_published_metric_is_simply_replaced():
    broken = revenue(status="invalid", problems=["plan failed"])
    merged = replace_source(snapshot(1, broken), snapshot(2, revenue()), "s1")
    assert merged.metrics == [revenue()]


def test_the_same_computation_under_a_new_name_becomes_a_synonym():
    renamed = revenue(id="dw.sales.total_payment", name="total_payment", label="총 결제금액")
    merged = replace_source(snapshot(1, revenue()), snapshot(2, revenue(), renamed), "s1")
    assert [m.id for m in merged.metrics] == ["dw.sales.revenue"]
    assert "총 결제금액" in merged.metrics[0].synonyms


def test_terms_users_defined_survive_a_reanalysis():
    from knoria_core.knowledge.model import TermKnowledge

    term = TermKnowledge(
        term="term_01",
        meaning="game_01_ko 나이트메어",
        source="conversation:c1",
        added_by="alice",
        added_at=datetime.now(UTC),
    )
    active = snapshot(3, revenue()).model_copy(update={"terms": [term]})
    assert replace_source(active, snapshot(4, revenue()), "s1").terms == [term]
