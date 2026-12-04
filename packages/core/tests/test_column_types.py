"""The knowledge's column types made the warehouse's for one source: only `type` changes,
only of that source's tables, only of the columns the catalog holds."""

from datetime import UTC, datetime

from core.knowledge.column_types import type_changes, with_catalog_types
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.sources.catalog import Catalog, Column, Table


def table(source: str, name: str, **types: str) -> TableKnowledge:
    return TableKnowledge(
        id=f"t_{name}",
        source_id=source,
        database="dw",
        name=name,
        columns=[
            ColumnKnowledge(name=c, type=t, label=f"{c} 이름", role="measure")
            for c, t in types.items()
        ],
    )


def knowledge() -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p",
        version=3,
        created_at=datetime.now(UTC),
        tables=[
            table("a", "orders", id="bigint", amount="double", note="string"),
            table("b", "orders_copy", id="bigint", amount="double"),
        ],
        analysis_runs=[],
        concepts=[],
        metrics=[],
        joins=[],
        code_domains=[],
    )


def catalog(*tables: Table) -> Catalog:
    return Catalog(captured_at=datetime.now(UTC), databases=["dw"], tables=list(tables))


def held(name: str, **types: str) -> Table:
    return Table(
        database="dw", name=name, columns=[Column(name=c, type=t) for c, t in types.items()]
    )


def test_a_source_s_columns_take_the_catalog_s_types_and_keep_all_else():
    before = knowledge()
    now = catalog(
        held("orders", id="bigint", amount="decimal(6,3)"),
        held("orders_copy", id="bigint", amount="decimal(6,3)"),
    )

    after = with_catalog_types(before, "a", now)

    assert type_changes(before, "a", now) == {("t_orders", "amount"): ("double", "decimal(6,3)")}
    [orders, other] = after.tables
    assert [c.type for c in orders.columns] == ["bigint", "decimal(6,3)", "string"]
    # Another source's table of the same columns is its own: untouched.
    assert other == before.tables[1]
    # Its words and roles are as they were; only the type moved.
    assert [c.model_dump(exclude={"type"}) for c in orders.columns] == [
        c.model_dump(exclude={"type"}) for c in before.tables[0].columns
    ]
    assert after.model_dump(exclude={"tables"}) == before.model_dump(exclude={"tables"})


def test_nothing_changes_when_the_knowledge_says_the_catalog_s_types():
    before = knowledge()
    same = catalog(held("orders", id="bigint", amount="double", note="string"))

    assert type_changes(before, "a", same) == {}
    assert with_catalog_types(before, "a", same) is before
