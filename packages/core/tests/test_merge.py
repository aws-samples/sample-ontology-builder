from datetime import UTC, datetime

from knoria_core.analysis.interpret import Filter
from knoria_core.knowledge.edit import ExclusionReject, ProposalReject, apply_changes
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


def test_a_proposal_names_the_analysis_that_made_it():
    published = snapshot(1, revenue())
    again = snapshot(2, revenue(filters=[]))
    merged = replace_source(published, again, "s1")
    [metric] = merged.metrics
    assert metric.proposed is not None and metric.proposed_by == "run2"
    # The next analysis that agrees with the published definition clears it.
    agreeing = replace_source(merged, snapshot(3, revenue()), "s1")
    assert agreeing.metrics[0].proposed is None and agreeing.metrics[0].proposed_by is None


def test_an_exclusion_the_checks_held_back_names_the_analysis_too():
    held = SALES.model_copy(
        update={
            "columns": [
                ColumnKnowledge(name="amt", type="double"),
                ColumnKnowledge(name="yn", type="string", proposed_exclusion="Y"),
            ]
        }
    )
    fresh = snapshot(1).model_copy(update={"tables": [held]})
    for merged in (replace_source(None, fresh, "s1"), replace_source(snapshot(0), fresh, "s1")):
        yn = next(c for c in merged.tables[0].columns if c.name == "yn")
        assert yn.proposed_exclusion_by == "run1"


def test_a_declined_definition_is_not_proposed_again():
    published = snapshot(1, revenue())
    unfiltered = revenue(filters=[])
    proposed = replace_source(published, snapshot(2, unfiltered), "s1")
    declined = apply_changes(proposed, [ProposalReject(metric="dw.sales.revenue")])
    again = replace_source(declined, snapshot(3, revenue(filters=[])), "s1")
    assert again.metrics[0].proposed is None
    # A definition not declined yet is still proposed.
    other = replace_source(declined, snapshot(4, revenue(time_column="amt")), "s1")
    assert other.metrics[0].proposed is not None


def test_a_declined_exclusion_is_neither_proposed_nor_applied_again():
    def with_yn(**yn) -> KnowledgeSnapshot:
        columns = [
            ColumnKnowledge(name="amt", type="double"),
            ColumnKnowledge(name="yn", type="string", **yn),
        ]
        return snapshot(1).model_copy(
            update={"tables": [SALES.model_copy(update={"columns": columns})]}
        )

    declined = apply_changes(
        replace_source(None, with_yn(proposed_exclusion="Y"), "s1"),
        [ExclusionReject(table="dw.sales", column="yn")],
    )
    for fresh in (with_yn(proposed_exclusion="Y"), with_yn(excludes_rows_when="Y")):
        yn = next(
            c for c in replace_source(declined, fresh, "s1").tables[0].columns if c.name == "yn"
        )
        assert (yn.excludes_rows_when, yn.proposed_exclusion, yn.declined_exclusions) == (
            None,
            None,
            ["Y"],
        )


def test_a_republished_run_is_listed_once():
    first = snapshot(1)
    again = replace_source(first, snapshot(1), "s1")
    assert again.analysis_runs == ["run1"]
