from datetime import UTC, datetime, timedelta

import pytest
from rdflib import Namespace
from rdflib.compare import isomorphic

from core.knowledge.edit import ConceptMerge, ConceptRemove, ConceptUpdate, EditError, apply_change
from core.knowledge.impact import reached
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    KnowledgeSnapshot,
    MetricKnowledge,
    RelationType,
    TableKnowledge,
)
from core.knowledge.publication import requires_review
from core.knowledge.rdf import KN, mapping_graph, ontology_graph
from core.knowledge.references import validate_references
from core.query.join_contract import JoinVerification, signature
from core.query.linking import Bm25, documents, index_for


def known():
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="dw.sales",
                database="dw",
                name="sales",
                source_id="s",
                columns=[ColumnKnowledge(name="amount", type="double")],
            )
        ],
        joins=[],
        code_domains=[],
        metrics=[],
        concepts=[Concept(name=n, label=n) for n in ["person", "customer", "product"]],
        relation_types=[
            RelationType(
                name="buys",
                label="buys",
                domain="customer",
                range="product",
            ),
            RelationType(name="knows", label="knows", domain="customer", range="customer"),
        ],
    )


def test_merge_moves_both_relation_ends_and_remove_refuses_live_references():
    before = known()
    with pytest.raises(EditError, match="buys"):
        apply_change(before, ConceptRemove(concept="customer"))
    after = apply_change(before, ConceptMerge(concept="customer", into="person"))
    assert [(r.domain, r.range) for r in after.relation_types] == [
        ("person", "product"),
        ("person", "person"),
    ]
    validate_references(after)
    assert before.relation_types[0].domain == "customer"


def test_relation_types_are_reached_when_their_concept_changes():
    before = known()
    [customer] = [c for c in before.concepts if c.name == "customer"]
    changed = customer.model_copy(update={"identifiers": [*customer.identifiers, "dw.other.id"]})
    after = before.model_copy(
        update={"concepts": [changed if c.name == "customer" else c for c in before.concepts]}
    )
    assert {r.id for r in reached(before, after) if r.kind == "relation_type"} == {"buys", "knows"}


def test_a_concept_s_new_label_reaches_no_relation_type():
    # Its words alone changed: nothing resting on the concept reads them.
    before = known()
    after = apply_change(before, ConceptUpdate(concept="customer", label="Retail customer"))
    assert [(r.kind, r.effect) for r in reached(before, after)] == [("concept", "words")]


def test_ratio_rdf_preserves_its_denominator_and_round_trips():
    numerator = MetricKnowledge(
        id="dw.sales.amount",
        name="amount",
        label="amount",
        table="dw.sales",
        aggregation="sum",
        target_column="amount",
        time_column=None,
    )
    denominator = numerator.model_copy(
        update={
            "id": "dw.sales.count",
            "name": "count",
            "aggregation": "count",
            "target_column": None,
        }
    )
    ratio = numerator.model_copy(update={"divide_by": denominator.id})
    plain = known().model_copy(update={"metrics": [numerator, denominator]})
    divided = known().model_copy(update={"metrics": [ratio, denominator]})
    graph = ontology_graph(divided)
    ns = Namespace("urn:knoria:p:")
    assert (ns["metric/dw__sales__amount"], KN.divideBy, ns["metric/dw__sales__count"]) in graph
    assert not isomorphic(graph, ontology_graph(plain))
    assert isomorphic(graph, type(graph)().parse(data=graph.serialize(format="turtle")))


def test_measurement_refresh_is_automatic_but_meaning_and_unknown_fields_wait():
    before = known()
    table = before.tables[0]
    measured = before.model_copy(
        update={
            "version": 2,
            "analysis_runs": ["r2"],
            "tables": [table.model_copy(update={"rows": 200, "partition_bytes": 4096})],
        }
    )
    assert not requires_review(before, measured)
    for field, value in [("grain", "one refund"), ("key_columns", ["amount"])]:
        changed = measured.model_copy(update={"tables": [table.model_copy(update={field: value})]})
        assert requires_review(before, changed)
    assert requires_review(before, before.model_copy(update={"future_rule": True}))


def test_join_measurement_time_can_refresh_but_its_execution_guarantees_need_review():
    from test_query_semantics import SHOP

    before = SHOP.model_copy(deep=True)
    relationship = before.joins[0]
    relationship.verification = JoinVerification(
        signature=signature(relationship.pairs, relationship.parent_conditions),
        measured_at=datetime.now(UTC),
        child_sampled=False,
    )
    refreshed = before.model_copy(deep=True)
    refreshed.joins[0].verification.measured_at += timedelta(seconds=1)
    refreshed.joins[0].verification.all_child_rows_matched = True
    assert not requires_review(before, refreshed)
    for field, value in [
        ("child_scope", " WHERE day = '2026-10-17'"),
        ("parent_scope", " WHERE code_group = 'country'"),
        ("child_sampled", True),
        ("child_types", {"id": "bigint"}),
        ("signature", "changed-comparison"),
        ("aligned_days", ["2026-10-17"]),
    ]:
        changed = refreshed.model_copy(deep=True)
        setattr(changed.joins[0].verification, field, value)
        assert requires_review(before, changed), field


def test_bm25_cache_separates_project_version_and_visible_content():
    before = known()
    index = index_for(before)
    assert index_for(before) is index
    assert index.rank("sales amount") == Bm25(documents(before)).rank("sales amount")
    for update in [{"project_id": "other"}, {"version": 2}, {"tables": []}]:
        assert index_for(before.model_copy(update=update)) is not index
    restricted = before.model_copy(
        update={
            "tables": [before.tables[0].model_copy(update={"columns": []})],
        }
    )
    assert index_for(restricted) is not index


@pytest.mark.parametrize("render", [ontology_graph, mapping_graph])
def test_legacy_rdf_name_collisions_are_refused_without_rewriting_existing_names(render):
    before = known()
    table = before.tables[0]
    collision = before.model_copy(
        update={"tables": [table.model_copy(update={"id": name}) for name in ["a.b__c", "a__b.c"]]}
    )
    with pytest.raises(ValueError, match="identifier collision"):
        render(collision)


@pytest.mark.parametrize("render", [ontology_graph, mapping_graph])
def test_code_domain_ids_cannot_collapse_two_dictionaries(render):
    from core.knowledge.model import CodeDomain

    snapshot = known().model_copy(
        update={
            "code_domains": [
                CodeDomain(
                    id=f"dw.codes:kind={kind}",
                    table="dw.sales",
                    code_column="code",
                    label_column="label",
                    values={"1": label},
                )
                for kind, label in [("a.b", "Mobile"), ("a__b", "Web")]
            ]
        }
    )
    with pytest.raises(EditError, match="code_domain identifier collision"):
        render(snapshot)


def test_historical_missing_denominator_is_readable_but_cannot_be_republished():
    from core.knowledge.edit import MetricUpdate
    from core.knowledge.integrity_errors import KnowledgeIntegrityError
    from core.knowledge.references import MISSING_DENOMINATOR, annotate_missing_denominators

    metric = MetricKnowledge(
        id="dw.sales.ratio",
        name="ratio",
        label="Ratio",
        table="dw.sales",
        aggregation="sum",
        target_column="amount",
        time_column=None,
        divide_by="missing",
    )
    old = known().model_copy(update={"metrics": [metric]})
    renamed = apply_change(old, MetricUpdate(metric=metric.id, label="Revenue per payer"))
    warned = annotate_missing_denominators(renamed)
    assert warned.metrics[0].problems == [MISSING_DENOMINATOR + "분모 지표가 없습니다: missing"]
    assert old.metrics[0].problems == []
    assert annotate_missing_denominators(warned).metrics[0].problems == warned.metrics[0].problems
    with pytest.raises(KnowledgeIntegrityError):
        validate_references(renamed, old)
    for changed in [
        metric.model_copy(update={"id": "dw.sales.new"}),
        metric.model_copy(update={"divide_by": "other_missing"}),
    ]:
        with pytest.raises(KnowledgeIntegrityError):
            validate_references(old.model_copy(update={"metrics": [changed]}), old)
    fixed = warned.model_copy(update={"metrics": [metric.model_copy(update={"divide_by": None})]})
    assert validate_references(fixed, old).metrics[0].problems == []
    restored = warned.model_copy(
        update={
            "metrics": [
                *warned.metrics,
                metric.model_copy(update={"id": "missing", "divide_by": None}),
            ]
        }
    )
    assert validate_references(restored, warned).metrics[0].problems == []
    with pytest.raises(KnowledgeIntegrityError):
        validate_references(old, restored)


def test_reference_normalization_is_pure_idempotent_and_preserves_historical_definitions():
    from core.knowledge.integrity_errors import KnowledgeIntegrityError
    from core.knowledge.model import DefinitionPair, MetricComputation, NameCollision
    from core.knowledge.references import normalize_references

    metric = MetricKnowledge(
        id="amount", name="amount", label="Amount", table="dw.sales",
        aggregation="sum", target_column="amount", time_column=None,
    )  # fmt: skip
    denominator = metric.model_copy(
        update={"id": "rows", "name": "rows", "aggregation": "count", "target_column": None}
    )
    metric = metric.model_copy(
        update={
            "divide_by": denominator.id,
            "proposed": metric.model_copy(update={"divide_by": "future-denominator"}),
            "declined": [
                MetricComputation(
                    aggregation="sum",
                    target_column="amount",
                    time_column=None,
                    divide_by="old-denominator",
                ),
                MetricComputation(
                    aggregation="sum",
                    target_column="amount",
                    time_column=None,
                    divide_by=denominator.id,
                ),
            ],
        }
    )
    good = DefinitionPair(metrics=("amount", "rows"), smaller="rows", decided="amount")
    original = known().model_copy(
        update={
            "metrics": [metric, denominator],
            "definition_pairs": [
                good,
                DefinitionPair(metrics=("amount", "gone")),
                DefinitionPair(metrics=("amount", "amount")),
                DefinitionPair(metrics=("amount", "rows"), smaller="gone"),
                DefinitionPair(metrics=("amount", "rows"), decided="gone"),
            ],
            "name_collisions": [
                NameCollision(word="amount", metrics=["amount", "gone", "rows", "rows"]),
                NameCollision(word="old", metrics=["amount", "gone"]),
            ],
            "edits": [{"kind": "metric.remove", "metric": "old-denominator"}],
        }
    )
    before = original.model_dump_json()
    normalized, report = normalize_references(original)
    assert normalized.definition_pairs == [good]
    assert normalized.name_collisions == [NameCollision(word="amount", metrics=["amount", "rows"])]
    assert [item.reason for item in report.removed_definition_pairs] == [
        "missing_metric",
        "same_metric",
        "invalid_smaller",
        "invalid_decision",
    ]
    assert len(report.changed_name_collisions) == 2
    assert report.model_dump(mode="json")["changed"]
    assert normalized.metrics[0].proposed is None
    assert normalized.metrics[0].declined == [metric.declined[1]]
    assert report.archived_metric_proposals[0].value == metric.proposed
    assert report.archived_declined_definitions[0].value == metric.declined[0]
    assert normalized.metrics[0].divide_by == metric.divide_by
    assert normalized.metrics[1] == denominator and normalized.edits == original.edits
    assert original.model_dump_json() == before
    again, second = normalize_references(normalized)
    assert again is normalized and not second.changed
    assert validate_references(normalized).metrics == normalized.metrics
    with pytest.raises(KnowledgeIntegrityError) as invalid:
        validate_references(original)
    assert invalid.value.detail["code"] == "knowledge.invalid_derived_reference"
