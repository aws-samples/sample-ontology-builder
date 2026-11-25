"""A source removed from the knowledge, or one of its tables: what is the source's goes,
by the rules a re-analysis that found those tables gone keeps; nothing else changes."""

from datetime import UTC, datetime

from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    ConceptRelation,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
)
from core.knowledge.source_removal import removed_tables, without_source


def table(source: str, name: str, *columns: str) -> TableKnowledge:
    return TableKnowledge(
        id=f"dw.{name}",
        source_id=source,
        database="dw",
        name=name,
        columns=[ColumnKnowledge(name=c, type="bigint") for c in columns],
    )


def metric(name: str, on: str) -> MetricKnowledge:
    return MetricKnowledge(
        id=f"dw.{on}.{name}",
        name=name,
        label=name,
        table=f"dw.{on}",
        aggregation="count",
        target_column=None,
        filters=[],
        time_column=None,
    )


def knowledge() -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p",
        version=4,
        created_at=datetime.now(UTC),
        analysis_runs=["run-a", "run-b"],
        tables=[
            table("a", "orders", "id", "customer_id"),
            table("a", "items", "order_id"),
            table("b", "customers", "id"),
        ],
        joins=[
            JoinKnowledge(
                id="j1",
                child_table="dw.orders",
                parent_table="dw.customers",
                pairs=[("customer_id", "id")],
                cardinality="N:1",
                inner_safe=True,
            ),
            JoinKnowledge(
                id="j2",
                child_table="dw.items",
                parent_table="dw.orders",
                pairs=[("order_id", "id")],
                cardinality="N:1",
                inner_safe=True,
            ),
        ],
        code_domains=[],
        concepts=[
            Concept(
                name="고객", label="고객", identifiers=["dw.customers.id", "dw.orders.customer_id"]
            ),
            Concept(name="주문", label="주문", identifiers=["dw.orders.id", "dw.items.order_id"]),
        ],
        concept_relations=[
            ConceptRelation(
                id="r1", subject="주문", object="고객", table="dw.orders", columns=["customer_id"]
            ),
            ConceptRelation(
                id="r2", subject="고객", object="고객", table="dw.customers", columns=["id"]
            ),
        ],
        metrics=[
            metric("orders", "orders"),
            metric("lines", "items"),
            metric("people", "customers"),
        ],
        terms=[
            TermKnowledge(
                term="단골",
                meaning="자주 사는 고객",
                source="conversation",
                added_by="u1",
                added_at=datetime.now(UTC),
            )
        ],
        source_context={"a": "주문 설명", "b": "고객 설명"},
    )


def test_a_removed_source_takes_its_tables_joins_metrics_and_identifiers_only():
    removed, skipped = without_source(knowledge(), "a")
    assert [t.id for t in removed.tables] == ["dw.customers"]
    assert removed.joins == []
    assert [m.id for m in removed.metrics] == ["dw.customers.people"]
    concepts = {c.name: c.identifiers for c in removed.concepts}
    assert concepts == {"고객": ["dw.customers.id"]}
    # The project's own: its terms and the source context of another source stay.
    assert [t.term for t in removed.terms] == ["단골"]
    assert removed.source_context == {"b": "고객 설명"}
    # A relation read on a table that is gone goes; one on another source's stays.
    assert [r.id for r in removed.concept_relations] == ["r2"]
    assert removed.analysis_runs == ["run-a", "run-b"] and skipped == []


def test_one_table_of_a_source_removed_keeps_the_rest_of_it():
    removed, _ = without_source(knowledge(), "a", frozenset({"dw.items"}))
    assert [t.id for t in removed.tables] == ["dw.orders", "dw.customers"]
    assert [(j.child_table, j.parent_table) for j in removed.joins] == [
        ("dw.orders", "dw.customers")
    ]
    assert sorted(m.id for m in removed.metrics) == ["dw.customers.people", "dw.orders.orders"]
    assert {c.name: c.identifiers for c in removed.concepts}["주문"] == ["dw.orders.id"]
    # The source's explanation stays while the source does.
    assert removed.source_context["a"] == "주문 설명"


def test_a_persons_edit_about_a_removed_table_is_skipped_and_named():
    edit = {"kind": "metric.update", "metric": "dw.items.lines", "label": "주문 줄 수"}
    active = knowledge().model_copy(update={"edits": [edit]})
    removed, skipped = without_source(active, "a")
    assert all(m.id != "dw.items.lines" for m in removed.metrics)
    assert len(skipped) == 1 and "dw.items.lines" in skipped[0]


def test_what_a_removal_takes_is_the_sources_tables_it_names():
    assert removed_tables(knowledge(), "a", None) == {"dw.orders", "dw.items"}
    assert removed_tables(knowledge(), "a", frozenset({"dw.items", "dw.customers"})) == {"dw.items"}
    assert removed_tables(knowledge(), "z", None) == frozenset()


def test_nothing_of_another_source_changes():
    before = knowledge()
    removed, _ = without_source(before, "a")
    other = next(t for t in before.tables if t.source_id == "b")
    assert removed.tables == [other]
    assert [m for m in removed.metrics] == [m for m in before.metrics if m.table == other.id]
