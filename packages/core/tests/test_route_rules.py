"""A document's rule of the relation an attribute of some rows is read through (대여의 지점은
처리한 직원의 소속 매장) reads a spec's condition or breakdown on another column of that
attribute's concept (the rented copy's store) through the rule's relation."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.knowledge.model import Concept, ConceptBinding, MetricKnowledge
from core.query.plan import PlanRefusal, compile_plan
from core.query.route_rules import routed
from core.query.spec import Condition, Dimension, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

RENTAL = table(
    "dw.rental",
    [
        column("rental_id", "bigint", "identifier"),
        column("inventory_id", "bigint", "identifier"),
        column("staff_id", "bigint", "identifier"),
    ],
)
INVENTORY = table(
    "dw.inventory",
    [column("inventory_id", "bigint", "identifier"), column("store_id", "bigint", "identifier")],
    role="dimension",
)
STAFF = table(
    "dw.staff",
    [column("staff_id", "bigint", "identifier"), column("store_id", "bigint", "identifier")],
    role="dimension",
)
STORE = table("dw.store", [column("store_id", "bigint", "identifier")], role="dimension")
TO_STAFF = join("dw.rental", "dw.staff", ("staff_id", "staff_id"))
STORE_CONCEPT = Concept(
    name="store",
    label="매장",
    bindings=[
        ConceptBinding(table=t, columns=["store_id"], identity=t == "dw.store")
        for t in ("dw.inventory", "dw.staff", "dw.store")
    ],
)
RENTALS = MetricKnowledge(
    id="rentals", name="rentals", label="대여 건수", table="dw.rental", aggregation="count",
    target_column=None, time_column=None,
)  # fmt: skip


def knowledge(*, rule=True, joins=None):
    known = snapshot(
        [RENTAL, INVENTORY, STAFF, STORE],
        joins=joins
        if joins is not None
        else [
            join("dw.rental", "dw.inventory", ("inventory_id", "inventory_id")),
            TO_STAFF,
            join("dw.inventory", "dw.store", ("store_id", "store_id")),
            join("dw.staff", "dw.store", ("store_id", "store_id")),
        ],
        metrics=[RENTALS],
    ).model_copy(update={"concepts": [STORE_CONCEPT]})
    if rule:
        read = {
            "rows": "dw.rental", "table": "dw.staff", "column": "store_id", "name": "대여의 지점",
            "via": [TO_STAFF.id], "concept": "store",
        }  # fmt: skip
        known._document_definitions = [
            SimpleNamespace(
                usable=True,
                structure={"mapped": True, "reads": [read]},
                document_name="운영 지표 정의서",
                document_id="doc",
            )
        ]
    return known


def by_store(**extra) -> QuerySpec:
    fields = {
        "answerable": True,
        "measures": [Measure(metric="rentals", label="대여 건수")],
        "filters": [Condition(table="dw.inventory", column="store_id", op="=", value="2")],
    }
    return QuerySpec(**(fields | extra))


def test_a_condition_on_another_column_of_the_concept_is_read_through_the_rule():
    spec, notes = routed(knowledge(), by_store())
    [read] = spec.filters
    assert (read.table, read.column, read.via) == ("dw.staff", "store_id", [TO_STAFF.id])
    assert [n.code for n in notes] == ["document.route"]
    sql = compile_plan(knowledge(), spec).sql
    assert '"staff"' in sql and '"inventory"' not in sql


def test_a_breakdown_is_read_so_too_and_a_relation_the_model_wrote_gives_way():
    dimension = Dimension(table="dw.inventory", column="store_id", label="지점")
    spec, _ = routed(knowledge(), by_store(filters=[], dimensions=[dimension]))
    assert (spec.dimensions[0].table, spec.dimensions[0].via) == ("dw.staff", [TO_STAFF.id])
    # The model's own relation to the rented copy's store is no person's choice.
    written = Condition(
        table="dw.inventory", column="store_id", op="=", value="2",
        via=["dw.rental->dw.inventory"],
    )  # fmt: skip
    read, notes = routed(knowledge(), by_store(filters=[written]))
    assert (read.filters[0].table, read.filters[0].via) == ("dw.staff", [TO_STAFF.id])
    assert [n.code for n in notes] == ["document.route"]


def test_no_rule_or_a_rule_whose_relation_is_gone_reads_nothing_otherwise():
    assert routed(knowledge(rule=False), by_store()) == (by_store(), [])
    gone = knowledge(joins=[join("dw.rental", "dw.inventory", ("inventory_id", "inventory_id"))])
    assert routed(gone, by_store()) == (by_store(), [])


def test_rules_that_disagree_are_neither_taken_whatever_their_order():
    """2026-11-30 review: with the staff's store and the rented copy's both said, the first
    document listed decided the relation."""
    other = {
        "rows": "dw.rental", "table": "dw.inventory", "column": "store_id", "name": "대여의 지점",
        "via": ["dw.rental->dw.inventory"], "concept": "store",
    }  # fmt: skip
    for order in (1, -1):
        known = knowledge()
        known._document_definitions = [
            *known._document_definitions,
            SimpleNamespace(
                usable=True,
                structure={"mapped": True, "reads": [other]},
                document_name="재고 운영 규정",
                document_id="doc2",
            ),
        ][::order]
        spec, notes = routed(known, by_store())
        assert spec.filters == by_store().filters
        [said] = notes
        assert said.code == "document.route_conflict"
        assert said.params["documents"] == "'운영 지표 정의서', '재고 운영 규정'"


def test_two_documents_saying_the_same_rule_are_one_rule():
    known = knowledge()
    [first] = known._document_definitions
    known._document_definitions = [
        first,
        SimpleNamespace(**{**vars(first), "document_name": "지점 운영 안내", "document_id": "d3"}),
    ]
    spec, notes = routed(known, by_store())
    assert (spec.filters[0].table, spec.filters[0].column) == ("dw.staff", "store_id")
    assert [n.params["document"] for n in notes] == ["운영 지표 정의서, 지점 운영 안내"]


TO_STORE = [TO_STAFF.id, "dw.staff->dw.store"]
BY_COPY = ["dw.rental->dw.inventory", "dw.inventory->dw.store"]


def of_the_store(*via) -> Condition:
    return Condition(table="dw.store", column="store_id", op="=", value="2", via=list(via))


def ruled_by_the_store(**more):
    """The rule reads the store table's own column, which both relations lead to."""
    known = knowledge(**more)
    [said] = known._document_definitions
    [read] = said.structure["reads"]
    read |= {"table": "dw.store", "via": TO_STORE}
    return known


def test_the_rules_own_column_named_by_no_relation_is_read_through_the_rules():
    known = ruled_by_the_store()
    with pytest.raises(PlanRefusal, match=r"path\.ambiguous"):
        compile_plan(known, by_store(filters=[of_the_store()]))
    spec, notes = routed(known, by_store(filters=[of_the_store()]))
    assert spec.filters[0].via == TO_STORE
    assert [n.code for n in notes] == ["document.route"]
    sql = compile_plan(known, spec).sql
    assert '"staff"' in sql and '"inventory"' not in sql
    dimension = Dimension(table="dw.store", column="store_id", label="지점")
    spec, notes = routed(known, by_store(filters=[], dimensions=[dimension]))
    assert (spec.dimensions[0].via, [n.code for n in notes]) == (TO_STORE, ["document.route"])
    # Another relation named to it is the question's own.
    own = by_store(filters=[of_the_store(*BY_COPY)])
    assert routed(known, own) == (own, [])


def test_the_rules_own_column_only_the_rules_relation_leads_to_is_left_as_written():
    """Nothing else could be meant: the plan reads it so, and no document need say it."""
    known = ruled_by_the_store()
    known.joins = [j for j in known.joins if j.id not in BY_COPY]
    asked = by_store(filters=[of_the_store()])
    assert routed(known, asked) == (asked, [])


def test_the_rules_relation_is_not_given_to_figures_of_other_rows_beside_them():
    """Each figure's rows read the column their own way: the rentals' relation is no path of
    the inventory's."""
    known = ruled_by_the_store()
    held = Measure(table="dw.inventory", aggregation="count", label="재고")
    asked = by_store(
        measures=[*by_store().measures, held],
        filters=[],
        dimensions=[Dimension(table="dw.store", column="store_id", label="지점")],
    )
    assert routed(known, asked) == (asked, [])


def test_a_spec_written_as_the_rule_reads_it_still_says_the_documents_rule():
    """The writer read the document and wrote the staff's store itself: nothing to move,
    but the answer's review is told the relation is the document's (2026-12-02: unsaid,
    the review doubted it and the answer was refused)."""
    written = Condition(table="dw.staff", column="store_id", op="=", value="2", via=[TO_STAFF.id])
    spec, notes = routed(knowledge(), by_store(filters=[written]))
    assert spec.filters == [written]
    assert [(n.code, n.params["document"]) for n in notes] == [
        ("document.route", "운영 지표 정의서")
    ]
    # Another relation to the same column is no reading of the rule: unsaid.
    other = written.model_copy(update={"via": ["dw.rental->dw.inventory"]})
    assert routed(knowledge(), by_store(filters=[other]))[1] == []
