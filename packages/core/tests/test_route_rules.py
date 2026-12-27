"""A document's rule of the relation an attribute of some rows is read through (대여의 지점은
처리한 직원의 소속 매장) reads a spec's condition or breakdown on another column of that
attribute's concept (the rented copy's store) through the rule's relation."""

import sys
from datetime import date
from functools import cache
from itertools import product
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.analysis.athena import QueryResult
from core.analysis.interpret import EmptyMeaning, Filter
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import (
    Concept,
    ConceptBinding,
    MetricKnowledge,
    SameRows,
)
from core.query.answer import answer
from core.query.join_choice import JoinPathChoice, apply, signature
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.resolve_tables import candidate_paths, relationships
from core.query.plan.same_rows import reads, standing_for
from core.query.route_rules import _Asked, _Ruling, routed, routes, settled
from core.query.spec import (
    ColumnRef,
    ColumnsCompared,
    Condition,
    ConditionTree,
    Dimension,
    Expression,
    Gap,
    InnerQuery,
    Measure,
    Period,
    QuerySpec,
    RecordSource,
    RowsIn,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import TODAY, _ran, column, join, snapshot, table
from test_same_rows import filled, measured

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


def said_by(known, read, document="재고 운영 규정", **structure):
    """The knowledge with a rule of another document beside those it has."""
    known._document_definitions = [
        *known._document_definitions,
        SimpleNamespace(
            usable=True,
            structure={"mapped": True, "reads": [read], **structure},
            document_name=document,
            document_id=document,
        ),
    ]
    return known


def one_so_far(known):
    """As an analysis leaves it that read every rental by the staff's store and by the copy's
    and found one store by both (plan/same_rows.py)."""
    joins = {j.id: j for j in known.joins}
    fact = SameRows(
        table="dw.rental", other_table="dw.store", paths=[TO_STORE, BY_COPY],
        read=[reads([joins[i] for i in path]) for path in (TO_STORE, BY_COPY)],
        rows=400, met=400,
    )  # fmt: skip
    return known.model_copy(update={"same_rows": [fact]})


def of_the_store(*via) -> Condition:
    return Condition(table="dw.store", column="store_id", op="=", value="2", via=list(via))


def ruled_by_the_store(**more):
    """The rule reads the store table's own column, which both relations lead to."""
    known = knowledge(**more)
    [said] = known._document_definitions
    [read] = said.structure["reads"]
    read |= {"table": "dw.store", "via": TO_STORE}
    return known


def by_the_store(*via) -> Dimension:
    return Dimension(table="dw.store", column="store_id", label="지점", via=list(via))


@pytest.mark.parametrize(
    "asked",
    [
        by_store(filters=[of_the_store()]),
        by_store(filters=[], dimensions=[by_the_store()]),
        by_store(
            filters=[],
            measures=[Measure(metric="rentals", label="대여 건수", filters=[of_the_store()])],
        ),
    ],
)
def test_the_rules_own_column_named_by_no_relation_is_asked_about_until_they_are_one(asked):
    """2026-12-25: what a document says is approved by no one, so where several relations lead
    to the column the person is asked, as with no rule. Where each reaches one row nothing is
    asked, and the rule's is read: the rows may part tomorrow, and it says which counts then."""
    known = ruled_by_the_store()
    assert routed(known, asked) == (asked, [])
    with pytest.raises(PlanRefusal, match=r"path\.ambiguous"):
        compile_plan(known, asked)
    known = one_so_far(known)
    spec, notes = routed(known, asked)
    [measure] = spec.measures
    assert [ref.via for ref in (*spec.filters, *spec.dimensions, *measure.filters)] == [TO_STORE]
    assert [(n.code, n.params["document"]) for n in notes] == [
        ("document.route", "운영 지표 정의서")
    ]
    sql = compile_plan(known, spec).sql
    assert '"staff"' in sql and '"inventory"' not in sql


def test_another_relation_named_to_the_rules_own_column_is_the_questions_own():
    own = by_store(filters=[of_the_store(*BY_COPY)])
    for known in (ruled_by_the_store(), one_so_far(ruled_by_the_store())):
        assert routed(known, own) == (own, [])


@pytest.mark.parametrize("third", ["another", "the last"])
def test_of_three_relations_two_of_them_one_it_is_asked_about_still(third):
    """What is left to ask is asked, whichever of the two the rule names, and wherever the
    third comes among them."""
    joins = [
        *knowledge(rule=False).joins,
        join("dw.rental", "dw.staff", ("inventory_id", "staff_id")).model_copy(
            update={"id": third}
        ),
    ]
    known = one_so_far(ruled_by_the_store(joins=joins))
    asked = by_store(filters=[of_the_store()])
    assert routed(known, asked) == (asked, [])
    with pytest.raises(PlanRefusal, match=r"path\.ambiguous"):
        compile_plan(known, asked)


def test_the_rules_relation_is_not_read_for_others_no_analysis_read_it_with():
    """Columns of the rental's own found since the rule was read, one store by both: nothing
    says the staff's is that one too."""
    own = [
        join("dw.rental", "dw.store", (column, "store_id")).model_copy(update={"id": column})
        for column in ("inventory_id", "rental_id")
    ]
    known = ruled_by_the_store(joins=[*knowledge(rule=False).joins, *own])
    one = SameRows(
        table="dw.rental", other_table="dw.store", paths=[[j.id] for j in own],
        read=[reads([j]) for j in own], rows=400, met=400,
    )  # fmt: skip
    known = known.model_copy(update={"same_rows": [one]})
    asked = by_store(filters=[of_the_store()])
    assert routed(known, asked) == (asked, [])
    assert "join.same_rows" in {n.code for n in compile_plan(known, asked).notes}


# What a structure says of a rule that is of some of its rows ("온라인 대여의 지점은 …"), or
# with a part no column says.
SOME = {
    "conditions": [{"table": "dw.rental", "column": "inventory_id", "op": "<", "value": "100"}],
    "comparisons": [
        {
            "table": "dw.rental", "column": "inventory_id", "op": ">", "factor": 1.0,
            "other": "staff_id",
        }
    ],
    "related_rows": [{"table": "dw.inventory", "conditions": [], "absent": False}],
    "unmapped": ["온라인 대여"],
}  # fmt: skip


@pytest.mark.parametrize("part", SOME)
def test_a_rule_of_some_of_its_rows_is_not_applied_to_a_question_of_others_and_is_said_so(part):
    """2026-12-25: "the online rentals' store is the staff's" counted the counter's too. Asked of
    every rental, or where what says which the rule is of is not read here, it is read as with no
    rule, and the answer says which document's was passed over."""
    known = one_so_far(ruled_by_the_store())
    [said] = known._document_definitions
    said.structure |= {part: SOME[part]}
    for asked in (
        by_store(),
        by_store(filters=[of_the_store()]),
        by_store(filters=[], dimensions=[by_the_store()]),
    ):
        spec, [passed] = routed(known, asked)
        assert spec == asked and passed.code == "document.route_partial"
        assert passed.params["documents"] == "'운영 지표 정의서'"
    # Written as it says already, it is as any other: nothing was passed over.
    asked = by_store(filters=[of_the_store(*TO_STORE)])
    assert routed(known, asked) == (asked, [])
    assert settled(known) == {}
    # Said with nothing in it, it is of every row.
    said.structure |= {part: []}
    assert [n.code for n in routed(known, by_store())[1]] == ["document.route"]


COPYS = {
    "rows": "dw.rental", "table": "dw.inventory", "column": "store_id", "name": "대여의 지점",
    "via": ["dw.rental->dw.inventory"], "concept": "store",
}  # fmt: skip
STAFFS = COPYS | {"table": "dw.staff", "via": [TO_STAFF.id]}


def test_a_rule_of_some_rows_that_reads_them_otherwise_is_a_conflict_with_the_one_of_all():
    """ "A rental's store is the staff's", and in another document "the online rentals' is the
    copy's": the first says nothing true of the online ones, so it is taken for none."""
    known = said_by(knowledge(), COPYS, conditions=SOME["conditions"])
    of_the_copy = Dimension(table="dw.inventory", column="store_id", label="지점")
    asked = by_store(filters=[], dimensions=[of_the_copy])
    spec, notes = routed(known, asked)
    assert spec == asked
    assert [(n.code, n.params["documents"]) for n in notes] == [
        ("document.route_conflict", "'운영 지표 정의서', '재고 운영 규정'")
    ]
    assert ("dw.rental", "dw.store") not in settled(known)


def test_a_rule_of_some_rows_that_reads_them_as_the_one_of_all_does_leaves_it_applied():
    known = said_by(knowledge(), STAFFS, conditions=SOME["conditions"])
    spec, notes = routed(known, by_store())
    assert spec.filters[0].via == [TO_STAFF.id]
    # By the document whose rule is of every rental.
    assert [(n.code, n.params["document"]) for n in notes] == [
        ("document.route", "운영 지표 정의서")
    ]


def test_two_rules_of_some_rows_are_neither_applied_nor_told_to_disagree():
    """Each may be right of its own: the online rentals' store, and the counter's."""
    known = said_by(knowledge(rule=False), COPYS, conditions=SOME["conditions"])
    known = said_by(known, STAFFS, "온라인 운영 규정", unmapped=SOME["unmapped"])
    spec, notes = routed(known, by_store())
    # Read by the copy's, as the first says of some: the other's is the one passed over.
    assert spec == by_store()
    assert [(n.code, n.params["documents"]) for n in notes] == [
        ("document.route_partial", "'온라인 운영 규정'")
    ]
    assert settled(known) == {}


def test_what_the_documents_say_is_told_of_the_rules_table_and_of_the_concepts_own():
    """From the staff's store_id on to the store, whose key it is: so a question on the
    store's city follows it, though the rule names no city."""
    staffs, on = (TO_STAFF.id,), tuple(TO_STORE)
    assert settled(knowledge()) == {
        ("dw.rental", "dw.staff"): staffs,
        ("dw.rental", "dw.store"): on,
    }
    assert settled(ruled_by_the_store()) == {("dw.rental", "dw.store"): on}
    assert settled(knowledge(rule=False)) == {}
    # Two documents that say one relation, whichever of the two columns each names.
    known = said_by(knowledge(), STAFFS | {"table": "dw.store", "via": TO_STORE})
    assert settled(known)["dw.rental", "dw.store"] == on
    # Two that differ go neither before the other, whatever order they come in.
    differ = said_by(knowledge(), COPYS)
    for order in (1, -1):
        differ._document_definitions = differ._document_definitions[::order]
        assert settled(differ) == {
            ("dw.rental", "dw.staff"): staffs,
            ("dw.rental", "dw.inventory"): ("dw.rental->dw.inventory",),
        }


def test_what_a_rules_column_leads_on_to_is_the_concepts_own_rows_by_that_column_alone():
    joins = knowledge(rule=False).joins
    [on] = [j for j in joins if j.id == TO_STORE[1]]
    rest = [j for j in joins if j is not on]
    to_staff = {("dw.rental", "dw.staff"): (TO_STAFF.id,)}
    by_another = on.model_copy(update={"pairs": [("staff_id", "store_id")]})
    by_two = on.model_copy(update={"pairs": [("store_id", "store_id"), ("staff_id", "region")]})
    for other in (by_another, by_two):
        assert settled(knowledge(joins=[*rest, other])) == to_staff
    # Two joins of that column to the store: neither is said.
    twice = [*joins, on.model_copy(update={"id": "again", "parent_conditions": ["store_id > 0"]})]
    assert settled(knowledge(joins=twice)) == to_staff
    # A table that is not where the concept's rows are, or whose values are not the concept's,
    # or that the column is a part of the key of: it says nothing of which of its rows.
    for not_its_key in ({"identity": False}, {"aligned": False}, {"columns": ["store_id", "no"]}):
        known = knowledge()
        [concept] = known.concepts
        bound = [
            b.model_copy(update=not_its_key) if b.table == "dw.store" else b
            for b in concept.bindings
        ]
        known.concepts = [concept.model_copy(update={"bindings": bound})]
        assert settled(known) == to_staff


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


# ---- rows that come after the analysis, and part the relations it read as one -------------

KEYS = {
    "dw.rental": "rental_id", "dw.inventory": "inventory_id", "dw.staff": "staff_id",
    "dw.store": "store_id",
}  # fmt: skip


@cache
def rented():
    """Each store's copies are rented out by its own staff: a rental's store is one, by the copy
    and by the staff, of 10 rentals at each of 40 stores, 8 stores to a city. Then the staff of
    store 1 rents out 50 copies of store 2. Every other rental is online, and of the 50 one in
    five. What an analysis of the first knows, what one of them all does, and the tables with
    every row in them."""
    more = {
        "dw.store": [column("city", "string", "dimension")],
        "dw.rental": [column("channel", "string", "dimension", values=["online", "counter"])],
    }
    known = knowledge(rule=False)
    known = known.model_copy(
        update={
            "tables": [
                t.model_copy(
                    update={
                        "key_columns": [KEYS[t.id]],
                        "columns": [*t.columns, *more.get(t.id, [])],
                    }
                )
                for t in known.tables
            ],
            "joins": [
                j.model_copy(update={"parent_unique": True, "coverage": 1.0}) for j in known.joins
            ],
        }
    )
    channel = ("counter", "online")
    rows = {
        "dw.rental": [(i, i % 80, i % 40, channel[i % 2]) for i in range(400)],
        "dw.inventory": [(i, i % 40) for i in range(80)],
        "dw.staff": [(i, i % 40) for i in range(40)],
        "dw.store": [(i, f"city {i % 5}") for i in range(40)],
    }
    more_rented = [(1000 + i, 2, 1, channel[i % 5 == 0]) for i in range(50)]
    later = {**rows, "dw.rental": [*rows["dw.rental"], *more_rented]}
    told, parted = measured(known, rows), measured(known, later)
    assert len(told.same_rows) == 1 and parted.same_rows == []
    return told, parted, filled(told, later)


def ruled(known, *reads_, **structure):
    """The knowledge with a document's rule for each of `reads_`."""
    known = known.model_copy()
    known._document_definitions = []
    for i, read in enumerate(reads_):
        known = said_by(known, read, f"문서 {i}", **structure)
    return known


def answered(known, tables, spec):
    """What the question counts, and what is said of the relation it was read by."""
    spec, notes = routed(known, spec)
    planned = compile_plan(known, spec)
    said = {n.code for n in (*notes, *planned.notes)}
    return sorted(_ran(tables, planned.sql)), said & {
        "document.route", "document.route_conflict", "document.route_partial", "join.same_rows"
    }  # fmt: skip


def naming(spec, via):
    """The question with every reference to the store by the relation `via`."""

    def at(value):
        if isinstance(value, list):
            return [at(v) for v in value]
        if not isinstance(value, dict):
            return value
        here = "via" in value and value.get("table") == "dw.store"
        return {k: at(v) for k, v in value.items()} | ({"via": via} if here else {})

    return QuerySpec.model_validate(at(spec.model_dump(mode="json")))


# The rule as it is read most often, on the staff's own store, and on the store itself.
BY_THE_STAFF = {
    "the staff's": STAFFS,
    "the store's": STAFFS | {"table": "dw.store", "via": TO_STORE},
}
COUNT = Measure(table="dw.rental", aggregation="count", label="대여 건수")
COPIES = Measure(table="dw.inventory", aggregation="count", label="재고")
STORE_1 = of_the_store().model_copy(update={"value": "1"})
CITY_1 = Condition(table="dw.store", column="city", op="=", value="city 1")
CITY = Dimension(table="dw.store", column="city", label="도시")
A_RENTAL = Dimension(table="dw.rental", column="rental_id", label="대여")
# Of each: the rows it answers by the staff's store, and by the copy's, or how many.
UNSAID = {
    "a city's": (by_store(filters=[CITY_1]), [(130,)], [(80,)]),
    "by city": (
        by_store(filters=[], dimensions=[CITY]),
        [("city 0", 80), ("city 1", 130), ("city 2", 80), ("city 3", 80), ("city 4", 80)],
        [("city 0", 80), ("city 1", 80), ("city 2", 130), ("city 3", 80), ("city 4", 80)],
    ),
    "each store's of a city": (
        by_store(filters=[CITY_1], dimensions=[by_the_store()]),
        [(1, 60), *((store, 10) for store in range(6, 40, 5))],
        [(store, 10) for store in range(1, 40, 5)],
    ),
    "a store's, listed": (
        QuerySpec(
            answerable=True,
            records_from=RecordSource(table="dw.rental"),
            dimensions=[A_RENTAL],
            filters=[STORE_1],
            limit=1000,
        ),
        60,
        10,
    ),
    "a city's mean of its stores'": (
        QuerySpec(
            answerable=True,
            over=InnerQuery(measures=[COUNT], dimensions=[by_the_store(), CITY]),
            measures=[Measure(table="over", aggregation="avg", column="m0", label="평균")],
            dimensions=[Dimension(table="over", column="d1", label="도시")],
            filters=[Condition(table="over", column="d1", op="=", value="city 1")],
        ),
        [("city 1", 16.25)],
        [("city 1", 10.0)],
    ),
    "a city's beside its copies": (
        by_store(measures=[COUNT, COPIES], filters=[CITY_1]),
        [(130, 16)],
        [(80, 16)],
    ),
    # Said by the rule on the store itself alone: the staff's own store is no copy's.
    "a store's beside its copies": (
        by_store(measures=[COUNT, COPIES], filters=[STORE_1]),
        [(60, 2)],
        [(10, 2)],
    ),
}


@pytest.mark.parametrize(
    ("asked", "rule"),
    [
        (asked, rule)
        for asked in UNSAID
        for rule in BY_THE_STAFF
        if (asked, rule) != ("a store's beside its copies", "the staff's")
    ],
)
def test_a_question_that_names_no_relation_counts_as_the_document_says_once_the_rows_part(
    asked, rule
):
    """2026-12-25: asked by the store's own column, the rule was read; by its city, a list, a
    figure of figures or two tables' figures, the plan followed the copy's, and what came after
    the analysis was counted by it."""
    told, parted, tables = rented()
    spec, by_staff, by_copy = UNSAID[asked]

    def of(known, asked_=spec):
        rows, said = answered(known, tables, asked_)
        return (len(rows) if isinstance(by_staff, int) else rows), said

    if COPIES not in spec.measures:  # a relation named is one table's, no other's
        assert of(ruled(told), naming(spec, TO_STORE)) == (by_staff, set())
    counted, said = of(ruled(told, BY_THE_STAFF[rule]))
    # Said to be the document's, or the one followed of those that are one.
    assert counted == by_staff and said and said <= {"document.route", "join.same_rows"}
    # As the copy's is with no rule, or with one that says so, or with two that differ.
    copys = COPYS | {"table": "dw.store", "via": BY_COPY}
    assert of(ruled(told))[0] == of(ruled(told, copys))[0] == by_copy
    assert of(ruled(told, copys, BY_THE_STAFF[rule]))[0] == by_copy
    assert of(ruled(told, BY_THE_STAFF[rule], unmapped=["온라인 대여"]))[0] == by_copy
    # The next analysis finds them two, and it is asked which is meant.
    with pytest.raises(PlanRefusal, match=r"path\.ambiguous"):
        of(ruled(parted, BY_THE_STAFF[rule]))


# ---- two things of one concept, asked at once ---------------------------------------------

OF_COPY = {"table": "dw.inventory", "column": "store_id"}
OF_STAFF = {"table": "dw.staff", "column": "store_id"}
BY_STAFF, BY_THE_COPY = (Dimension(**ref, label=ref["table"]) for ref in (OF_STAFF, OF_COPY))
BY_STAFFS_STORE, BY_COPYS_STORE = by_the_store(*TO_STORE), by_the_store(*BY_COPY)


def of(ref, *stores):
    return Condition(**ref, op="in", value=[str(store) for store in stores])


OF_STORE_1 = [of(OF_STAFF, 1)]
OF_THE_COPYS_1 = COUNT.model_copy(update={"filters": [of(OF_COPY, 1)]})
OF_THE_STAFFS_1 = COUNT.model_copy(update={"filters": OF_STORE_1, "label": "직원 매장의 대여"})
APART = ColumnsCompared(column=ColumnRef(**OF_COPY), op="!=", other=ColumnRef(**OF_STAFF))
BY_APP = Condition(table="dw.rental", column="channel", op="=", value="app")  # none is
STAFF_1_COPIES = [(1, 1, 10), (1, 2, 50)]
# What each asks by the staff's store and by the copy's, and its answer after the rows part.
TWO_THINGS = {
    "by both": (by_store(dimensions=[BY_STAFF, BY_THE_COPY], filters=OF_STORE_1), STAFF_1_COPIES),
    "by both, the staff's through the store": (
        by_store(dimensions=[BY_STAFFS_STORE, BY_THE_COPY], filters=OF_STORE_1),
        STAFF_1_COPIES,
    ),
    "by both, the copy's through the store": (
        by_store(dimensions=[BY_STAFF, BY_COPYS_STORE], filters=OF_STORE_1),
        STAFF_1_COPIES,
    ),
    "one within the other": (by_store(filters=[*OF_STORE_1, of(OF_COPY, 2)]), [(50,)]),
    "one within the other, written as one condition": (
        by_store(filters=[ConditionTree(all_of=[*OF_STORE_1, of(OF_COPY, 2)])]),
        [(50,)],
    ),
    "one within the other, of three": (
        by_store(filters=[of(OF_STAFF, 1, 2), of(OF_COPY, 2, 3), of(OF_STAFF, 1, 3)]),
        [(50,)],
    ),
    "one but the other": (
        by_store(filters=[*OF_STORE_1, Condition(**OF_COPY, op="!=", value="1")]),
        [(50,)],
    ),
    "a figure of each": (
        by_store(filters=[], measures=[OF_THE_STAFFS_1, OF_THE_COPYS_1]),
        [(60, 10)],
    ),
    "where they differ": (
        by_store(filters=[ConditionTree(columns=APART)], dimensions=[BY_THE_COPY]),
        [(2, 50)],
    ),
    "where they differ, or of a channel": (
        by_store(
            filters=[ConditionTree(any_of=[ConditionTree(columns=APART), BY_APP])],
            dimensions=[BY_THE_COPY],
        ),
        [(2, 50)],
    ),
}


@pytest.mark.parametrize("rule", BY_THE_STAFF)
@pytest.mark.parametrize("asked", TWO_THINGS)
def test_two_things_a_question_tells_apart_are_never_made_one_by_the_rule(asked, rule):
    """2026-12-25: "by the staff's store and by the copy's" was answered by the staff's twice
    (1, 1, 60), and was before relations were read as one."""
    told, parted, tables = rented()
    spec, expected = TWO_THINGS[asked]
    for known in (told, parted):
        rows, said = answered(ruled(known, BY_THE_STAFF[rule]), tables, spec)
        assert rows == expected and said <= {"document.route"}


def of_each(*figures, **more) -> QuerySpec:
    """The rentals counted of the conditions of each of `figures`, or what is computed of them."""
    measures = [
        f if isinstance(f, Measure) else COUNT.model_copy(update={"label": f"n{i}", "filters": f})
        for i, f in enumerate(figures)
    ]
    return by_store(**({"filters": [], "measures": measures} | more))


def share(of_, other, **more) -> Measure:
    return Measure(label="비율", derive={"op": "ratio", "of": of_, "other": other}, **more)


def its_part(place, *filters) -> Measure:
    """One of the figures a document's number is computed of."""
    return COUNT.model_copy(update={"filters": [*filters], "held": f"{A_NUMBER}#{place}"})


STORE_2 = of(OF_COPY, 2)
OF_TWO = [*OF_STORE_1, STORE_2]
AT_THE_COUNTER = Condition(table="dw.rental", column="channel", op="=", value="counter")
SINCE = Condition(table="dw.rental", column="rental_id", op=">=", value="1000")  # the 50
A_NUMBER = "doc:0a1b2c3d@1234"
# Where one figure is of two stores: what each is of, and its rentals after the rows part.
EACH_OF_ITS_OWN = {
    "store 1, and the two": (of_each([of(OF_COPY, 1)], OF_TWO), [(60, 50)]),
    "store 1, the two, and store 2": (
        of_each([of(OF_COPY, 1)], OF_TWO, [STORE_2]),
        [(60, 50, 10)],
    ),
    "the staff's 1, the copy's 1, and store 2": (
        of_each(OF_STORE_1, [of(OF_COPY, 1)], [STORE_2]),
        [(60, 10, 10)],
    ),
    "the staff's 1, the copy's 1, and all but store 2": (
        of_each(OF_STORE_1, [of(OF_COPY, 1)], [Condition(**OF_COPY, op="!=", value="2")]),
        [(60, 10, 440)],
    ),
    # Computed of the one of two: of the copy's store 2, how many are the staff's store 1's.
    "a share of the copy's store 2": (
        of_each([of(OF_COPY, 1)], OF_TWO, [STORE_2], share(1, 2)),
        [(60, 50, 60, 50 / 60)],
    ),
    "two shares of the copy's store 2": (
        of_each(OF_TWO, [STORE_2], [STORE_2, AT_THE_COUNTER], share(2, 1), share(0, 1)),
        [(50, 60, 50, 50 / 60, 50 / 60)],
    ),
    "a document's number of the copy's store 2": (
        of_each(
            [of(OF_COPY, 1)],
            share(2, 3, held=A_NUMBER),
            its_part(0, *OF_TWO),
            its_part(1, STORE_2),
        ),
        [(60, 50 / 60, 50, 60)],
    ),
    # What the question says of a store is said of all its figures.
    "of the staff's store 1": (
        of_each([STORE_2], [of(OF_COPY, 1)], filters=OF_STORE_1),
        [(50, 10)],
    ),
    "by the copy's store, of those since": (
        of_each(OF_TWO, [of(OF_COPY, 1)], dimensions=[BY_THE_COPY], filters=[SINCE]),
        [(2, 50, 0)],
    ),
    # A figure of other rows is of none of these.
    "beside the copies of store 2": (
        of_each(OF_STORE_1, [of(OF_COPY, 1)], COPIES.model_copy(update={"filters": [STORE_2]})),
        [(60, 10, 2)],
    ),
}


@pytest.mark.parametrize("rule", BY_THE_STAFF)
@pytest.mark.parametrize("asked", EACH_OF_ITS_OWN)
def test_a_figure_is_of_two_stores_by_what_is_said_of_it_alone(asked, rule):
    """2026-12-26: "the rentals of store 1, and those of the staff's store 1 and the copy's store
    2" were 10 and 50: the first was read by the copy's, for the second's sake."""
    told, parted, tables = rented()
    spec, expected = EACH_OF_ITS_OWN[asked]
    for known in (told, parted):
        known = ruled(known, BY_THE_STAFF[rule])
        rows, _ = answered(known, tables, spec)
        assert rows == [pytest.approx(row) for row in expected]
        read, _ = routed(known, spec)
        assert routed(known, read)[0] == read


BY_NET = Condition(table="dw.rental", column="channel", op="=", value="online")
ONE_STORE = {
    # Added to what the rule had read of the question before: "and store 1 too".
    "store 2 or online, or store 1": (
        by_store(filters=[ConditionTree(any_of=[of(OF_STAFF, 2), BY_NET, of(OF_COPY, 1)])]),
        [(260,)],
    ),
    "store 2 or store 3, or store 1": (
        by_store(
            filters=[ConditionTree(any_of=[of(OF_STAFF, 2), of(OF_STAFF, 3), of(OF_COPY, 1)])]
        ),
        [(80,)],
    ),
    "store 2 or store 1, by store": (
        by_store(
            filters=[ConditionTree(any_of=[of(OF_STAFF, 2), of(OF_COPY, 1)])],
            dimensions=[BY_STAFF],
        ),
        [(1, 60), (2, 10)],
    ),
    # Said by both on purpose, or once by each: a spec does not say which.
    "of the same": (by_store(filters=[*OF_STORE_1, of(OF_COPY, 1)]), [(60,)]),
    "of some of the same": (
        by_store(filters=[of(OF_STAFF, 1, 2), of(OF_COPY, 2, 3)]),
        [(10,)],
    ),
    "a figure of each": (
        by_store(filters=OF_STORE_1, measures=[COUNT, OF_THE_COPYS_1]),
        [(60, 60)],
    ),
    "either within one": (
        by_store(filters=[of(OF_STAFF, 1, 2), ConditionTree(any_of=[of(OF_COPY, 1)])]),
        [(60,)],
    ),
    "either": (
        by_store(filters=[ConditionTree(any_of=[of(OF_STAFF, 2), of(OF_COPY, 2)])]),
        [(10,)],
    ),
}


@pytest.mark.parametrize("rule", BY_THE_STAFF)
@pytest.mark.parametrize("asked", ONE_STORE)
def test_two_conditions_one_store_can_meet_are_of_one_and_read_by_the_rule(asked, rule):
    """The last five were held to be two stores, each read as written (10, 60, (60, 10), 10 and
    60), and so was the one store of a question and of the next: "of stores 1 and 2", then "not
    of 2", counted 10 of store 1's 60 (2026-12-25, THEN below). A spec says no more of the one
    than of the other. Read as one, a question that did mean both says one store twice, and is
    answered as before relations were read as one; it is read as two where no store could be
    both."""
    told, parted, tables = rented()
    spec, expected = ONE_STORE[asked]
    for known in (told, parted):
        answer = answered(ruled(known, BY_THE_STAFF[rule]), tables, spec)
        assert answer == (expected, {"document.route"})


# A condition on a store, and the stores it keeps: none is a store's with no number, which what
# says it is not one keeps.
HOLDS = [
    ({"op": "=", "value": "1"}, lambda s: s == 1),
    ({"op": "=", "value": "2"}, lambda s: s == 2),
    ({"op": "in", "value": ["1", "2"]}, lambda s: s in (1, 2)),
    ({"op": "in", "value": ["1", "3"]}, lambda s: s in (1, 3)),
    ({"op": "!=", "value": "1"}, lambda s: s != 1),
    ({"op": "!=", "value": "2"}, lambda s: s != 2),
    ({"op": "not in", "value": ["3", "4"]}, lambda s: s not in (3, 4)),
    ({"op": ">=", "value": "2"}, lambda s: s is not None and s >= 2),
    ({"op": "<", "value": "2"}, lambda s: s is not None and s < 2),
    ({"op": "between", "value": ["1", "9"]}, lambda s: s is not None and 1 <= s <= 9),
    ({"op": "is not null"}, lambda s: s is not None),
    ({"op": "is null"}, lambda s: s is None),
]


@pytest.mark.parametrize("rule", BY_THE_STAFF)
def test_one_store_no_row_can_be_of_twice_is_still_one(rule):
    """ "But for store 1: those of store 1, and them all": the first is none by either relation,
    which is not to say that the question tells the two apart. The other is read by the rule."""
    _, parted, tables = rented()
    but_1 = Condition(**OF_COPY, op="!=", value="1")
    spec = by_store(filters=[but_1], measures=[OF_THE_COPYS_1, COUNT])
    assert answered(ruled(parted, BY_THE_STAFF[rule]), tables, spec) == ([(0, 390)], READ)


@pytest.mark.parametrize("rule", BY_THE_STAFF)
def test_conditions_on_one_row_are_of_two_stores_only_where_no_store_meets_both(rule):
    """Each condition beside each other, one written on the staff's store and one on the copy's.
    2026-12-25: they were of one only where one kept all the other did, and of the questions
    answered by the rule before 85 of 653 were not."""
    known = ruled(knowledge(rule=False), BY_THE_STAFF[rule])
    for (one, keeps), (other, keeps_too) in product(HOLDS, repeat=2):
        met = any(keeps(s) and keeps_too(s) for s in (None, *range(-1, 12)))
        conditions = [Condition(**OF_STAFF, **one), Condition(**OF_COPY, **other)]
        for filters in (conditions, conditions[::-1]):
            spec, _ = routed(known, by_store(filters=filters))
            read = {(c.table, *c.via) for c in spec.filters}
            assert (("dw.inventory",) not in read) is met, (one, other)


# ---- one thing a question says by two columns that hold it ---------------------------------

OF_THE_COPYS_2 = COUNT.model_copy(update={"filters": [of(OF_COPY, 2)]})
OF_STORES_1_AND_2 = by_store(filters=[of(OF_COPY, 1, 2)])


def but(*stores):
    return of(OF_COPY, *stores).model_copy(update={"op": "not in"})


# A question, what the next one adds to it, and what that counts by the staff's store. The writer
# writes the copy's own store each time; the rule has read the first by then.
THEN = {
    "by store, then store 1 alone": (
        by_store(filters=[], dimensions=[BY_THE_COPY]),
        {"filters": [of(OF_COPY, 1)]},
        [(1, 60)],
    ),
    "store 1's, then by store": (
        by_store(filters=[of(OF_COPY, 1)]),
        {"dimensions": [BY_THE_COPY]},
        [(1, 60)],
    ),
    "store 1's, then store 2's beside it": (
        by_store(filters=[], measures=[OF_THE_COPYS_1]),
        {"measures": [OF_THE_COPYS_2]},
        [(60, 10)],
    ),
    "stores 1 and 2, then those of 2": (OF_STORES_1_AND_2, {"filters": [of(OF_COPY, 2)]}, [(10,)]),
    "stores 1 and 2, then those of 2 beside it": (
        OF_STORES_1_AND_2,
        {"measures": [OF_THE_COPYS_2]},
        [(70, 10)],
    ),
    # Conditions that only overlap: some stores of the one, and some of the other alone.
    "stores 1 and 2, then not 2": (OF_STORES_1_AND_2, {"filters": [but(2)]}, [(60,)]),
    "stores 1 and 2 by store, then not 2": (
        by_store(filters=[of(OF_COPY, 1, 2)], dimensions=[BY_THE_COPY]),
        {"filters": [but(2)]},
        [(1, 60)],
    ),
    "all but store 2, then not 1": (by_store(filters=[but(2)]), {"filters": [but(1)]}, [(380,)]),
    "stores 1, 2 and 3, then neither 2 nor 3": (
        by_store(filters=[of(OF_COPY, 1, 2, 3)]),
        {"filters": [but(2, 3)]},
        [(60,)],
    ),
    "stores 1 and 2, then what is of 2 and 3": (
        OF_STORES_1_AND_2,
        {"filters": [of(OF_COPY, 2, 3)]},
        [(10,)],
    ),
    "store 1 or online, then not 2": (
        by_store(filters=[ConditionTree(any_of=[of(OF_COPY, 1), BY_NET])]),
        {"filters": [but(2)]},
        [(250,)],
    ),
    "store 1's, then store 1's online": (
        by_store(filters=[of(OF_COPY, 1)]),
        {"filters": [of(OF_COPY, 1), BY_NET]},
        [(20,)],
    ),
}


@pytest.mark.parametrize("rule", BY_THE_STAFF)
@pytest.mark.parametrize("asked", THEN)
def test_one_store_said_in_two_questions_is_read_by_the_rule_in_both(asked, rule):
    """2026-12-25: "by store" said 60 of store 1, and "store 1 alone" after it 10: what the rule
    had read of the first and what the writer wrote again were taken for two stores."""
    told, parted, tables = rented()
    first, more, expected = THEN[asked]
    for known in (told, parted):
        known = ruled(known, BY_THE_STAFF[rule])
        kept, _ = routed(known, first)
        said = {part: [*getattr(kept, part), *parts] for part, parts in more.items()}
        assert answered(known, tables, kept.model_copy(update=said)) == (
            expected,
            {"document.route"},
        )


@pytest.mark.parametrize("rule", BY_THE_STAFF)
def test_a_store_of_no_relation_named_and_the_copys_are_one_where_each_reaches_one_row(rule):
    """ "Store 1's rentals by store": the breakdown is on the store itself, the condition on the
    copy's own column. No relation is asked about, and both are the rule's."""
    told, _, tables = rented()
    known = ruled(told, BY_THE_STAFF[rule])
    for spec in (
        by_store(dimensions=[by_the_store()], filters=[of(OF_COPY, 1)]),
        by_store(dimensions=[BY_THE_COPY], filters=[STORE_1]),
    ):
        assert answered(known, tables, spec) == ([(1, 60)], {"document.route"})


def picked(spec, field):
    """What a question answers where no analysis read the relations as one: which the store of
    `field` is by is asked, and the staff's is picked for the spec kept to be answered."""
    _, parted, tables = rented()
    known = ruled(parted, BY_THE_STAFF["the store's"])
    kept, _ = routed(known, spec)
    with pytest.raises(PlanRefusal, match=r"path\.ambiguous"):
        compile_plan(known, kept)
    choice = JoinPathChoice(
        field=field, start="dw.rental", table="dw.store", via=TO_STORE,
        signature=signature(known, TO_STORE),
    )  # fmt: skip
    return _ran(tables, compile_plan(known, apply(known, kept, choice)).sql)


def test_the_condition_beside_a_relation_a_person_picks_is_the_rules_by_then():
    asked = by_store(dimensions=[by_the_store()], filters=[of(OF_COPY, 1)])
    assert picked(asked, "dimensions.0") == [(1, 60)]


def test_a_store_no_row_can_be_of_beside_the_one_asked_about_is_kept_as_written():
    """Store 1's rentals of the copies of store 2: of two things, whichever the first is by."""
    assert picked(by_store(filters=[STORE_1, of(OF_COPY, 2)]), "filters.0") == [(50,)]


def test_what_other_rows_are_required_by_is_no_second_thing_of_these():
    """ "Of store 1's rentals, those paid at store 2": the payment's store is its own."""
    _, parted, _ = rented()
    paid_at = table(
        "dw.payment",
        [column(n, "bigint", "identifier") for n in ("payment_id", "rental_id", "store_id")],
    )
    pays = join("dw.payment", "dw.rental", ("rental_id", "rental_id"))
    known = held_by(parted.model_copy(), ("dw.payment", "store_id", False))
    known = known.model_copy(
        update={
            "tables": [*known.tables, paid_at.model_copy(update={"key_columns": ["payment_id"]})],
            "joins": [
                *known.joins,
                pays.model_copy(update={"parent_unique": True, "coverage": 1.0}),
            ],
        }
    )
    known = ruled(known, STAFFS)
    at_2 = RowsIn(
        table="dw.payment", subject="dw.rental",
        filters=[Condition(table="dw.payment", column="store_id", op="=", value="2")],
    )  # fmt: skip
    paid = COUNT.model_copy(update={"rows_in": [at_2]})
    split = Dimension(table="", column="", label="결제", rows_in=at_2)
    for more in ({"measures": [paid]}, {"rows_in": [at_2]}, {"dimensions": [split]}):
        spec, notes = routed(known, by_store(filters=[of(OF_COPY, 1)], **more))
        assert [c.via for c in spec.filters] == [[TO_STAFF.id]]
        assert [n.code for n in notes] == ["document.route"]
    # By store, each split so.
    spec, notes = routed(known, by_store(dimensions=[BY_THE_COPY, split]))
    assert (spec.dimensions[0].via, spec.dimensions[1]) == ([TO_STAFF.id], split)
    assert {n.code for n in notes} == {"document.route"}


@pytest.mark.parametrize("rule", BY_THE_STAFF)
def test_a_store_of_no_relation_named_beside_the_copys_is_asked_about_until_they_are_one(rule):
    """ "By store, and by the copy's store": two things still, and of the first nothing says
    which it is but the document."""
    told, parted, tables = rented()
    spec = by_store(dimensions=[by_the_store(), BY_THE_COPY], filters=OF_STORE_1)
    rows, said = answered(ruled(told, BY_THE_STAFF[rule]), tables, spec)
    assert rows == STAFF_1_COPIES and said and said <= {"document.route", "join.same_rows"}
    with pytest.raises(PlanRefusal, match=r"path\.ambiguous"):
        answered(ruled(parted, BY_THE_STAFF[rule]), tables, spec)


@pytest.mark.parametrize("rule", BY_THE_STAFF)
def test_one_thing_written_by_two_of_its_columns_is_read_by_the_rule_as_one_is(rule):
    """The staff's store and the store reached through the staff are one; a store named by no
    relation is the rule's to say."""
    _, parted, tables = rented()
    known = ruled(parted, BY_THE_STAFF[rule])
    spec = by_store(dimensions=[BY_STAFFS_STORE], filters=[of(OF_STAFF, 1, 2)])
    assert answered(known, tables, spec) == ([(1, 60), (2, 10)], {"document.route"})
    # The copy's own store, and the store through the copy.
    spec = by_store(dimensions=[BY_COPYS_STORE], filters=[of(OF_COPY, 1, 2)])
    by_copy = ([(1, 10), (2, 60)], set())
    if rule == "the staff's":
        assert answered(known, tables, spec) == ([(1, 60), (2, 10)], {"document.route"})
        spec = by_store(dimensions=[by_the_store()], filters=[of(OF_STAFF, 1, 2)])
        assert answered(known, tables, spec) == ([(1, 60), (2, 10)], {"document.route"})
    else:
        # The relation named to the rule's own column is the question's own, for both.
        assert answered(known, tables, spec) == by_copy
    # With no rule each is as written.
    spec = by_store(dimensions=[BY_COPYS_STORE], filters=[of(OF_COPY, 1, 2)])
    assert answered(ruled(parted), tables, spec) == by_copy


def held_by(known, *more):
    """The knowledge with more columns that hold a store: of each its table, column and key."""
    [concept] = known.concepts
    bound = [ConceptBinding(table=t, columns=[c], identity=key) for t, c, key in more]
    known.concepts = [concept.model_copy(update={"bindings": [*concept.bindings, *bound]})]
    return known


def test_the_rules_own_thing_is_read_by_its_column_beside_another():
    asked = by_store(filters=[], dimensions=[BY_STAFFS_STORE, BY_THE_COPY])
    spec, notes = routed(knowledge(), asked)
    assert [(d.table, d.via) for d in spec.dimensions] == [
        ("dw.staff", [TO_STAFF.id]), ("dw.inventory", [])
    ]  # fmt: skip
    assert [n.code for n in notes] == ["document.route"]


def test_another_column_of_the_table_reached_holds_another_store():
    """The store the staff's own answers to is a column of the store's, and not its key."""
    known = held_by(knowledge(), ("dw.store", "head_id", False))
    head = Dimension(table="dw.store", column="head_id", label="본점", via=TO_STORE)
    asked = by_store(filters=[], dimensions=[BY_STAFF, head])
    assert routed(known, asked) == (asked, [])


def test_a_key_that_leads_on_to_a_table_of_the_same_key_holds_one_store_still():
    signs = join("dw.store", "dw.sign", ("store_id", "store_id"))
    known = held_by(knowledge(), ("dw.sign", "store_id", False))
    known.joins = [*known.joins, signs]
    of_sign = Dimension(table="dw.sign", column="store_id", label="간판", via=[*TO_STORE, signs.id])
    spec, notes = routed(known, by_store(filters=[], dimensions=[BY_STAFF, of_sign]))
    assert {(d.table, *d.via) for d in spec.dimensions[1:]} == {("dw.staff", TO_STAFF.id)}
    assert [n.code for n in notes] == ["document.route"]


def test_a_relation_that_does_not_lead_to_its_column_is_not_the_rules_beside_it():
    """The copy's store written through the staff: refused, never the staff's asked twice."""
    wrong = BY_THE_COPY.model_copy(update={"via": TO_STORE})
    spec, _ = routed(knowledge(), by_store(filters=[], dimensions=[BY_STAFF, wrong]))
    assert spec.dimensions[1] == wrong
    with pytest.raises(PlanRefusal, match=r"path\.invalid"):
        compile_plan(knowledge(), spec)


def test_what_a_figure_is_computed_by_is_no_second_thing_of_the_breakdown_beside_it():
    """The rows' own store counted, by store: nothing is said twice, and the breakdown is the
    rule's. What a figure computes is as written."""
    known = knowledge()
    bound = ConceptBinding(table="dw.rental", columns=["rented_at"])
    [concept] = known.concepts
    known.concepts = [concept.model_copy(update={"bindings": [*concept.bindings, bound]})]
    own = MetricKnowledge(
        id="stores", name="stores", label="대여 지점 수", table="dw.rental",
        aggregation="count_distinct", target_column="rented_at", time_column=None,
    )  # fmt: skip
    known.metrics = [*known.metrics, own]
    written = Measure(
        table="dw.rental", aggregation="count_distinct", column="rented_at", label="대여 지점 수"
    )
    computed = Measure(
        table="dw.rental", aggregation="max", label="높은 지점 번호",
        expression=Expression(column=ColumnRef(**OF_COPY)),
    )  # fmt: skip
    for measure in (Measure(metric="stores", label="대여 지점 수"), written, computed):
        asked = by_store(measures=[measure], filters=[], dimensions=[BY_THE_COPY])
        spec, notes = routed(known, asked)
        assert spec.measures == [measure] and spec.dimensions[0].via == [TO_STAFF.id]
        assert [n.code for n in notes] == ["document.route"]


# ---- a rule of some of its rows, and a question of those -----------------------------------

NUMBER = {"table": "dw.rental", "column": "rental_id"}
A_CHANNEL = {"table": "dw.rental", "column": "channel"}
ONLINE, COUNTERS = (A_CHANNEL | {"op": "=", "value": v} for v in ("online", "counter"))
FROM_500 = NUMBER | {"op": ">", "value": "500"}
AT_STORE_1 = of(OF_COPY, 1)
# What is said of a rule: read by it, passed over, and at odds with another.
READ, PASSED, AT_ODDS = ({f"document.route{how}"} for how in ("", "_partial", "_conflict"))


def rented_by(*channels) -> Condition:
    return Condition(**A_CHANNEL, op="in", value=list(channels))


def of_channels(copys=None, staffs=None):
    """The rules of rentals by a channel each, of the copy's store and of the staff's."""
    _, parted, tables = rented()
    known = parted.model_copy()
    known._document_definitions = []
    for read, which in ((COPYS, copys), (STAFFS, staffs)):
        if which is not None:
            known = said_by(known, read, f"{read['table']} 규정", conditions=which)
    return known, tables


@pytest.mark.parametrize("rule", BY_THE_STAFF)
def test_a_rule_of_some_rows_is_read_of_a_question_that_counts_those_alone(rule):
    """2026-12-25: "the online rentals' store is the staff's", and the online rentals of store 1
    were counted by the copy's, 10 for 20, with nothing said."""
    _, parted, tables = rented()
    known = ruled(parted, BY_THE_STAFF[rule], conditions=[ONLINE])
    online = rented_by("online")
    # The question says which, or each figure does.
    figure = COUNT.model_copy(update={"filters": [online]})
    of_store_1 = by_store(filters=[AT_STORE_1, online])
    for spec in (of_store_1, by_store(filters=[AT_STORE_1], measures=[figure])):
        assert answered(known, tables, spec) == ([(20,)], READ)
    spec = by_store(filters=[of(OF_COPY, 1, 2), online], dimensions=[BY_THE_COPY])
    assert answered(known, tables, spec) == ([(1, 20)], READ)
    # Of every rental, of the counter's or beside a figure of them all, it says nothing of some.
    spec = by_store(filters=[AT_STORE_1])
    assert answered(known, tables, spec) == ([(10,)], PASSED)
    spec = by_store(filters=[AT_STORE_1, rented_by("counter")])
    assert answered(known, tables, spec) == ([(0,)], PASSED)
    spec = by_store(filters=[AT_STORE_1], measures=[figure, COUNT])
    assert answered(known, tables, spec) == ([(10, 10)], PASSED)
    # Where a part of it is of no column, nothing tells whether it is of those asked for.
    for part in ({}, {"conditions": [ONLINE]}):
        known = ruled(parted, BY_THE_STAFF[rule], unmapped=["2024년 3월 시행"], **part)
        assert answered(known, tables, of_store_1) == ([(10,)], PASSED)


@pytest.mark.parametrize(
    ("rules", "some", "said"),
    [([STAFFS], [], READ), ([STAFFS, COPYS], [], AT_ODDS), ([STAFFS], [ONLINE], PASSED)],
)
def test_what_is_said_of_one_column_is_said_once(rules, some, said):
    """ "Store 1's rentals and store 2's": the copy's store is written in each figure."""
    _, parted, _ = rented()
    spec = by_store(filters=[], measures=[OF_THE_COPYS_1, OF_THE_COPYS_2])
    _, notes = routed(ruled(parted, *rules, conditions=some), spec)
    assert [n.code for n in notes] == [*said]


def test_rules_of_different_rows_conflict_only_of_a_question_that_counts_both():
    known, tables = of_channels(copys=[ONLINE], staffs=[COUNTERS])
    of = {
        ("online",): ([(10,)], set()),  # it is written so already
        ("counter",): ([(40,)], READ),
        ("online", "counter"): ([(10,)], PASSED),
    }
    for channels, expected in of.items():
        spec = by_store(filters=[AT_STORE_1, rented_by(*channels)])
        assert answered(known, tables, spec) == expected
    # One of every rental with one of the online ones: the counter's are the first's alone.
    known, tables = of_channels(copys=[ONLINE], staffs=[])
    of = {("counter",): ([(40,)], READ), ("online",): ([(10,)], AT_ODDS)}
    for channels, expected in of.items():
        spec = by_store(filters=[AT_STORE_1, rented_by(*channels)])
        assert answered(known, tables, spec) == expected


def test_the_rest_of_the_store_is_read_by_the_rule_of_the_rows_asked_for_too():
    """The city of the store, where each relation has reached one row so far and none is named:
    by the staff's, as the store beside it is, of the rentals the rule is of; by the copy's, as
    with no rule, of any others."""
    told, parted, tables = rented()
    online, counters = rented_by("online"), rented_by("counter")
    known = ruled(told, STAFFS, conditions=[ONLINE])
    for spec, expected in (
        (by_store(filters=[AT_STORE_1, online], dimensions=[CITY]), [("city 1", 20)]),
        (
            by_store(filters=[CITY_1, online], dimensions=[BY_THE_COPY]),
            [(1, 20), (11, 10), (21, 10), (31, 10)],
        ),
        (by_store(filters=[CITY_1, online]), [(50,)]),
    ):
        assert answered(known, tables, spec) == (expected, READ)
    of_a_city = by_store(filters=[CITY_1, counters])
    assert answered(known, tables, of_a_city) == ([(40,)], {"join.same_rows"})
    # Where another document says otherwise of the online ones, the counter's alone are read by
    # the one of every rental.
    both = said_by(ruled(told, STAFFS), COPYS, conditions=[ONLINE])
    assert answered(both, tables, of_a_city) == ([(80,)], READ)
    assert answered(both, tables, by_store(filters=[CITY_1])) == ([(80,)], {"join.same_rows"})
    # Beside a figure of other rows, each reads the store its own way.
    beside = by_store(measures=[COUNT, COPIES], filters=[CITY_1])
    assert routed(both, beside) == (beside, [])
    # The next analysis finds them two: which is meant is asked.
    known = ruled(parted, STAFFS, conditions=[ONLINE])
    with pytest.raises(PlanRefusal, match=r"path\.ambiguous"):
        answered(known, tables, by_store(filters=[CITY_1, online]))


@pytest.mark.parametrize(
    ("asked", "rule", "expected"),
    [
        ([ONLINE], [ONLINE], True),
        ([ONLINE | {"op": "in", "value": ["online"]}], [ONLINE], True),
        ([ONLINE], [ONLINE | {"op": "in", "value": ["online", "app"]}], True),
        ([ONLINE | {"op": "in", "value": ["online", "app"]}], [ONLINE], None),
        ([COUNTERS], [ONLINE], False),
        ([ONLINE], [COUNTERS | {"op": "!="}], True),
        ([COUNTERS], [COUNTERS | {"op": "!="}], False),
        # What is not the counter's is online, or of a channel not listed: how many rows the
        # table holds is not known here, nor whether the profile read each of them.
        ([COUNTERS | {"op": "!="}], [ONLINE], None),
        ([], [ONLINE], None),
        # By how much, and beside what the rule says nothing of.
        ([NUMBER | {"op": ">=", "value": "1000"}], [FROM_500], True),
        ([NUMBER | {"op": "<", "value": "100"}], [FROM_500], False),
        ([NUMBER | {"op": ">", "value": "100"}], [FROM_500], None),
        ([FROM_500, ONLINE], [FROM_500], True),
        # Every condition of the rule, and one it has of what the rows point to.
        ([ONLINE], [ONLINE, FROM_500], None),
        ([OF_STAFF | {"op": "=", "value": "1"}], [OF_STAFF | {"op": "<", "value": "3"}], True),
        # An operator that means nothing is one no question holds.
        ([ONLINE], [ONLINE | {"op": "about"}], None),
    ],
)
def test_whether_a_question_counts_the_rows_a_rule_is_of_is_told_by_its_conditions(
    asked, rule, expected
):
    _, parted, _ = rented()
    known = ruled(parted, COPYS | {"rows": "dw.rental"}, conditions=rule)
    conditions = [Condition(**c) for c in asked]
    [read] = routes(known)
    assert _Ruling(_Asked(known, by_store(filters=conditions)), read).of_them is expected


def of_them(known, spec) -> bool | None:
    [read] = routes(known)
    return _Ruling(_Asked(known, spec), read).of_them


def of_rentals(known, channel=None, **more):
    """The rentals' table known so, and its channel."""
    rental, *others = known.tables
    columns = [
        c.model_copy(update=channel) if c.name == "channel" else c
        for c in [*rental.columns, *more.pop("columns", [])]
    ]
    rental = rental.model_copy(update={"rows": 450, "columns": columns, **more})
    return known.model_copy(update={"tables": [rental, *others]})


NOT_COUNTERS, AN_APPS = COUNTERS | {"op": "!="}, A_CHANNEL | {"op": "=", "value": "app"}


@pytest.mark.parametrize(
    ("asked", "expected"),
    [
        (NOT_COUNTERS, True),
        (A_CHANNEL | {"op": "not in", "value": ["counter"]}, True),
        ({"none_of": [COUNTERS]}, True),
        ({"none_of": [AN_APPS, {"any_of": [COUNTERS, AN_APPS]}]}, True),
        ({"none_of": [{"all_of": [COUNTERS]}, FROM_500]}, True),
        ({"any_of": [NOT_COUNTERS, ONLINE]}, True),
        # Of what is left the counter's too, or all of them.
        (AN_APPS | {"op": "!="}, None),
        ({"any_of": [NOT_COUNTERS, FROM_500]}, None),
        ({"none_of": [{"all_of": [COUNTERS, FROM_500]}]}, None),
        # None is left but the rentals of no channel, which are not the online ones.
        (A_CHANNEL | {"op": "not in", "value": ["counter", "online"]}, False),
        (ONLINE | {"op": "!="}, False),
        # Said of the channel, that it holds one: not which.
        (A_CHANNEL | {"op": "is not null", "value": ""}, None),
    ],
)
def test_what_is_not_of_one_value_is_of_the_others_where_every_one_is_listed(asked, expected):
    """ "The rentals that were not at the counter": the online ones, where the table holds no
    other channel; 2026-12-25: by the copy's store, 10 for 20."""
    _, parted, _ = rented()
    spec = by_store(filters=[AT_STORE_1, asked])
    assert of_them(ruled(of_rentals(parted), STAFFS, conditions=[ONLINE]), spec) is expected


@pytest.mark.parametrize(
    ("more", "known_whole"),
    [
        ({}, True),
        ({"rows": 5000}, True),
        ({"rows": 5001}, False),  # the list may be the profile's sample
        ({"rows": None}, False),  # nor was it counted
        ({"temporal_partition_keys": ["rental_id"]}, False),  # of its newest days alone
        ({"channel": {"values": []}}, False),
        (
            {
                "channel": {
                    "empty_means": EmptyMeaning(rows="전화 대여", count_label="전화 대여 수")
                }
            },
            False,
        ),
    ],
)
def test_a_list_of_values_is_every_value_only_of_a_table_read_whole(more, known_whole):
    _, parted, tables = rented()
    known = ruled(of_rentals(parted, **more), STAFFS, conditions=[ONLINE])
    spec = by_store(filters=[AT_STORE_1, Condition(**NOT_COUNTERS)])
    assert of_them(known, spec) is (True if known_whole else None)
    if "temporal_partition_keys" not in more:
        assert answered(known, tables, spec) == (
            ([(20,)], READ) if known_whole else ([(10,)], PASSED)
        )


ONLINE_ONES = RENTALS.model_copy(
    update={
        "id": "online",
        "label": "온라인 대여",
        "filters": [Filter(**{k: ONLINE[k] for k in ("column", "op", "value")})],
    }
)


def rate(id_, of, by_) -> MetricKnowledge:
    return of.model_copy(update={"id": id_, "label": id_, "divide_by": by_.id})


@pytest.mark.parametrize("rule", BY_THE_STAFF)
def test_what_a_metric_counts_of_the_rows_is_known_of_a_figure_of_it(rule):
    """2026-12-25: those of store 1 of a metric "the online rentals" were the copy's, 10 for 20:
    the condition is the metric's, and was not looked at."""
    _, parted, tables = rented()
    metrics = [
        RENTALS, ONLINE_ONES, rate("online share", ONLINE_ONES, RENTALS),
        rate("online of online", ONLINE_ONES, ONLINE_ONES),
        rate("all of online", RENTALS, ONLINE_ONES),
    ]  # fmt: skip
    known = ruled(parted, BY_THE_STAFF[rule], conditions=[ONLINE])
    known = known.model_copy(update={"metrics": metrics})
    online = rented_by("online")
    for measure, expected in (
        (Measure(metric="online", label="n"), ([(20,)], READ)),
        (Measure(metric="rentals", label="n"), ([(10,)], PASSED)),
        # A figure divided by another counts the rows of both, and holds its own to its conditions.
        (Measure(metric="online of online", label="n"), ([(1.0,)], READ)),
        (Measure(metric="online share", label="n"), ([(1.0,)], PASSED)),
        (Measure(metric="all of online", label="n"), ([(1.0,)], PASSED)),
        (
            Measure(metric="rentals", divide_by="online", filters=[online], label="n"),
            ([(1.0,)], READ),
        ),
        (Measure(metric="online", divide_by="rentals", label="n"), ([(1.0,)], PASSED)),
        (
            Measure(metric="rentals", divide_by="rentals", filters=[online], label="n"),
            ([(1.0,)], PASSED),
        ),
        (
            Measure(**COUNT.model_dump(exclude={"divide_by"}), divide_by="online"),
            ([(1.0,)], PASSED),
        ),
    ):
        spec = by_store(filters=[AT_STORE_1], measures=[measure])
        assert answered(known, tables, spec) == expected, measure
        # What the question says holds both.
        of_online = by_store(filters=[AT_STORE_1, online], measures=[measure])
        assert answered(known, tables, of_online)[1] == READ
    # What the copies are counted by says nothing of the rentals.
    copies = RENTALS.model_copy(update={"id": "copies", "table": "dw.inventory"})
    known = known.model_copy(update={"metrics": [*metrics, copies]})
    for metric, expected in (("online", True), ("rentals", None)):
        per_copy = Measure(metric=metric, divide_by="copies", label="n")
        assert of_them(known, by_store(filters=[AT_STORE_1], measures=[per_copy])) is expected


@cache
def rented_by_day():
    """The same rentals, each of a day of January 2026: the 1st to the 20th, one after another."""
    _, parted, tables = rented()
    rows = {t: tables.sql(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in KEYS}
    rows["dw.rental"] = [(*r, date(2026, 1, 1 + r[0] % 20)) for r in rows["dw.rental"]]
    known = of_rentals(parted, columns=[column("rented_on", "date", "time")])
    dated = [m.model_copy(update={"time_column": "rented_on"}) for m in (RENTALS, ONLINE_ONES)]
    return known.model_copy(update={"metrics": dated}), filled(known, rows)


A_DAY = {"table": "dw.rental", "column": "rented_on"}
FROM_THE_11TH = A_DAY | {"op": ">=", "value": "2026-01-11"}


def january(start, end, **more) -> Period:
    return Period(start=date(2026, 1, start), end=date(2026, 1, end), **more)


@pytest.mark.parametrize("rule", BY_THE_STAFF)
def test_the_days_a_question_asks_of_are_known_of_its_rows(rule):
    """ "From the 11th on, a rental's store is the staff's", and the rentals of store 1 from the
    11th to the 31st: days are written as the question's period, and as no condition; 2026-12-25:
    0 for 20."""
    known, tables = rented_by_day()
    later = ruled(known, BY_THE_STAFF[rule], conditions=[FROM_THE_11TH])
    both = ruled(known, BY_THE_STAFF[rule], conditions=[ONLINE, FROM_THE_11TH])
    a_day = Condition(**A_DAY, op="between", value=["2026-01-11", "2026-01-31"])
    online = rented_by("online")
    for ruling, asked, expected in (
        (later, {"filters": [AT_STORE_1, a_day]}, ([(20,)], READ)),
        (later, {"period": january(11, 31)}, ([(20,)], READ)),
        (later, {"period": january(16, 31)}, ([(10,)], READ)),
        (later, {"period": january(11, 31), "measures": [COUNT]}, ([(20,)], READ)),
        (later, {"period": january(10, 31)}, ([(0,)], PASSED)),
        (later, {"period": january(1, 10)}, ([(10,)], PASSED)),
        (both, {"period": january(11, 31), "filters": [AT_STORE_1, online]}, ([(4,)], READ)),
        (
            both,
            {"period": january(11, 31), "measures": [Measure(metric="online", label="n")]},
            ([(4,)], READ),
        ),
        (both, {"period": january(11, 31)}, ([(0,)], PASSED)),
    ):
        assert answered(ruling, tables, by_store(**{"filters": [AT_STORE_1], **asked})) == expected


def test_the_days_are_known_of_the_date_they_are_asked_on_and_of_no_other_days_rows():
    known, _ = rented_by_day()
    known = ruled(known, STAFFS, conditions=[FROM_THE_11TH])
    asked = {"filters": [AT_STORE_1], "period": january(11, 31)}
    count = Measure(metric="rentals", label="n")
    assert of_them(known, by_store(**asked, measures=[count])) is True
    before = count.model_copy(update={"period_shift": "previous", "label": "before"})
    assert of_them(known, by_store(**asked, measures=[count, before])) is None
    # A gap is from the row before, which may be of a day before.
    gap = Measure(
        table="dw.rental", aggregation="avg", label="n", gap=Gap(by="rented_on", per="staff_id")
    )
    assert of_them(known, by_store(**asked, measures=[gap])) is None
    # Of two dates the period is on the one it names; on neither where it names none.
    back = column("returned_on", "date", "time")
    dated = [
        RENTALS.model_copy(update={"id": time, "time_column": time})
        for time in ("rented_on", "returned_on")
    ]
    two = of_rentals(known, columns=[back]).model_copy(update={"metrics": dated})
    two._document_definitions = known._document_definitions
    on = {name: ColumnRef(table="dw.rental", column=name) for name in ("rented_on", "returned_on")}
    for measure, period, expected in (
        (COUNT, january(11, 31), None),
        (COUNT, january(11, 31, column=on["rented_on"]), True),
        (COUNT, january(11, 31, column=on["returned_on"]), None),
        # A metric is on the date of its own.
        (Measure(metric="rented_on", label="n"), january(11, 31), True),
        (Measure(metric="returned_on", label="n"), january(11, 31), None),
    ):
        spec = by_store(filters=[AT_STORE_1], period=period, measures=[measure])
        assert of_them(two, spec) is expected


def test_a_figure_of_the_period_before_is_of_the_days_it_is_moved_to():
    """2026-12-28: "the rentals of store 1 from the 16th to the 20th, and their change from the
    five days before", both after the rule began: 0 and 0 by the copy's store, for 10 and 10."""
    known, tables = rented_by_day()
    from_ = {"rule": FROM_THE_11TH, "a year before": A_DAY | {"op": ">=", "value": "2025-01-11"}}
    count = Measure(metric="rentals", label="n")
    for shift, since, period, expected in (
        ("previous", "rule", january(16, 20), ([(10, 10)], READ)),
        ("previous", "rule", january(15, 19), ([(0, 0)], PASSED)),
        ("year_ago", "rule", january(11, 20), ([(0, 0)], PASSED)),
        ("year_ago", "a year before", january(11, 20), ([(20, 0)], READ)),
        ("year_ago", "a year before", january(10, 20), ([(0, 0)], PASSED)),
    ):
        ruling = ruled(known, STAFFS, conditions=[from_[since]])
        before = count.model_copy(update={"period_shift": shift, "label": "before"})
        spec = by_store(filters=[AT_STORE_1], period=period, measures=[count, before])
        assert answered(ruling, tables, spec) == expected, (shift, since, period)
        # What it is divided by is of those days too.
        share = before.model_copy(update={"divide_by": "online"})
        spec = by_store(filters=[AT_STORE_1], period=period, measures=[count, share])
        assert of_them(ruling, spec) is (True if expected[1] == READ else None)


def of_its_days(known, first="2026-01-01", newest="2026-01-20", **of_the_date):
    """The knowledge once the table's own first and newest days are measured."""
    of_the_date = {"empty_share": 0.0} | of_the_date
    tables = [
        t.model_copy(
            update={
                "earliest_date": first,
                "newest_date": newest,
                "columns": [
                    c.model_copy(update=of_the_date) if c.name == "rented_on" else c
                    for c in t.columns
                ],
            }
        )
        if t.id == "dw.rental"
        else t
        for t in known.tables
    ]
    return known.model_copy(update={"tables": tables})


FROM_THE_1ST = A_DAY | {"op": ">=", "value": "2026-01-01"}


@pytest.mark.parametrize("rule", BY_THE_STAFF)
def test_a_rule_that_began_with_the_table_or_before_it_is_of_all_its_rows(rule):
    """2026-12-28: "from January 1 on, a rental's store is the staff's", of rentals the first of
    which is of that day: those of store 1, asked with no period, were the copy's, 10 for 60."""
    known, tables = rented_by_day()
    store_1 = by_store(filters=[AT_STORE_1])
    for known_of_it, since, expected in (
        ({}, FROM_THE_1ST, ([(60,)], READ)),
        ({}, A_DAY | {"op": ">=", "value": "2024-01-01"}, ([(60,)], READ)),
        ({}, A_DAY | {"op": ">", "value": "2025-12-31"}, ([(60,)], READ)),
        ({}, A_DAY | {"op": ">", "value": "2026-01-01"}, ([(10,)], PASSED)),
        # Where some rows are of no day, or nothing says that none is, they may be of any.
        ({"empty_share": 0.02}, FROM_THE_1ST, ([(10,)], PASSED)),
        ({"empty_share": None}, FROM_THE_1ST, ([(10,)], PASSED)),
        ({"first": None}, FROM_THE_1ST, ([(10,)], PASSED)),
        ({"first": "2025-12-31"}, FROM_THE_1ST, ([(10,)], PASSED)),
        # The newest is of the days up to today: a row may be of one ahead.
        ({}, A_DAY | {"op": "<=", "value": "2026-12-31"}, ([(10,)], PASSED)),
    ):
        ruling = ruled(of_its_days(known, **known_of_it), BY_THE_STAFF[rule], conditions=[since])
        assert answered(ruling, tables, store_1) == expected, (known_of_it, since)


def test_the_first_day_is_known_of_the_column_it_is_measured_on():
    known, _ = rented_by_day()
    known = of_its_days(known)
    a_day_back = A_DAY | {"column": "returned_on", "op": ">=", "value": "2026-01-01"}
    back = column("returned_on", "date", "time").model_copy(update={"empty_share": 0.0})
    two = of_rentals(known, columns=[back])
    store_1 = by_store(filters=[AT_STORE_1])
    for days, conditions, scoped, expected in (
        (known, [FROM_THE_1ST], False, True),
        (known, [FROM_THE_1ST], True, True),
        (two, [FROM_THE_1ST], False, True),
        (two, [a_day_back], False, None),
        # Whom a metric is kept from, not that it may be the one the day is measured by.
        (two, [FROM_THE_1ST], True, None),
    ):
        ruling = ruled(days, STAFFS, conditions=conditions)
        ruling._scoped = scoped
        assert of_them(ruling, store_1) is expected, (conditions, scoped)


def test_the_first_day_of_a_partitioned_table_is_of_its_partitions():
    """A partition is of one day, each of its rows with it. What is measured of any other column of
    the table is measured of one partition alone."""
    known, _ = rented_by_day()
    known = of_its_days(known)
    store_1 = by_store(filters=[AT_STORE_1])
    dt, office = (
        column(name, "varchar", role).model_copy(update={"partition_key": True})
        for name, role in (("dt", "time"), ("office", "dimension"))
    )
    since = A_DAY | {"column": "dt", "op": ">=", "value": "2026-01-01"}
    for partition, newest, first, conditions, expected in (
        (dt, "20260120", "20260101", [since], True),
        (dt, "20260120", "20251231", [since], None),
        (dt, "20260120", None, [since], None),
        (dt, "202601", "202601", [since], None),
        (dt, "20260120", "20260101", [FROM_THE_1ST], None),
        (office, None, None, [FROM_THE_1ST], None),
    ):
        more = {
            "temporal_partition_keys": ["dt"] if partition is dt else [],
            "latest_partition": {"dt": newest} if newest else {},
            "earliest_partition": {"dt": first} if first else {},
        }
        parted = of_rentals(known, columns=[partition], **more)
        ruling = ruled(parted, STAFFS, conditions=conditions)
        assert of_them(ruling, store_1) is expected, (partition.name, first, conditions)


def test_a_figure_of_days_before_the_tables_first_is_of_no_rows():
    """No rule is of it then, and none is kept by it from the figure beside it."""
    known, tables = rented_by_day()
    known = of_its_days(known)
    till_then = A_DAY | {"op": "<", "value": "2026-01-01"}
    count = Measure(metric="rentals", label="n")
    moved = count.model_copy(update={"period_shift": "previous", "label": "before"})
    # January, and its change from a December the table holds no row of.
    since_december = by_store(filters=[AT_STORE_1], period=january(1, 31), measures=[count, moved])
    december = Period(start=date(2025, 12, 1), end=date(2025, 12, 31))
    in_december = by_store(filters=[AT_STORE_1], period=december, measures=[count])
    alone = ruled(known, STAFFS, conditions=[FROM_THE_1ST])
    assert of_them(alone, since_december) is True
    assert of_them(alone, in_december) is False
    # With another rule of the days before, neither is against the other.
    both = said_by(ruled(known, COPYS, conditions=[till_then]), STAFFS, conditions=[FROM_THE_1ST])
    assert answered(both, tables, since_december) == ([(60, None)], READ)
    assert answered(both, tables, in_december) == ([(None,)], PASSED)


@pytest.mark.parametrize(
    "question",
    [
        "매장 1의 대여는 몇 건이야?",
        "How many rentals does store 1 have?",
        "店舗1の貸出は何件？",  # noqa: RUF001
    ],
)
def test_the_first_day_is_known_once_it_is_measured_for_the_question(question):
    """The knowledge keeps none of a table of no dated partition: it is measured as the question
    is read (application/questions/newest_data.py), before the rule is."""
    from test_restated_rows import NoModel, Writes

    known, tables = rented_by_day()
    known = ruled(of_its_days(known, first=None, newest=None), STAFFS, conditions=[FROM_THE_1ST])
    known._document_definitions = [
        DocumentDefinition(word="대여의 매장", meaning="직원의 소속 매장", **vars(d))
        for d in known._document_definitions
    ]

    def run_sql(_table, sql, *_checked):
        rows = [[None if v is None else str(v) for v in row] for row in _ran(tables, sql)]
        return QueryResult(columns=[], rows=rows, scanned_bytes=0)

    for fresh, expected in ((None, ["10"]), (of_its_days, ["60"])):
        found = answer(
            question,
            known,
            client=NoModel(),
            model_id="m",
            engine=Writes([by_store(filters=[AT_STORE_1])]),
            run_sql=run_sql,
            today=TODAY,
            fresh=fresh,
            check=False,
        )
        assert found.rows == [expected], [n.code for n in found.notes]


def test_a_rule_of_a_table_the_reader_may_not_see_reads_nothing_and_stops_nothing():
    """A figure that names the table all the same is refused by the plan, which says why."""
    known, _ = rented_by_day()
    own = STAFFS | {"table": "dw.rental", "column": "store_id", "via": []}
    of_all = ruled(known, own, conditions=[FROM_THE_11TH])
    hidden = of_all.model_copy(update={"tables": of_all.tables[1:], "joins": []})
    hidden._document_definitions = of_all._document_definitions
    spec = by_store(filters=[AT_STORE_1], period=january(11, 31), measures=[COUNT])
    assert of_them(hidden, spec) is None
    assert routed(hidden, spec)[0] == spec
    with pytest.raises(PlanRefusal, match=r"table\.unknown"):
        compile_plan(hidden, spec)


@pytest.mark.parametrize("rule", BY_THE_STAFF)
@pytest.mark.parametrize("asked", TWO_THINGS)
def test_a_rule_passed_over_is_said_where_a_question_tells_two_things_apart_too(asked, rule):
    """2026-12-25: a rule with a part no column says is not applied, and where the staff's store was
    written beside the copy's nothing said so."""
    _, parted, tables = rented()
    spec, expected = TWO_THINGS[asked]
    # The rule's own column by a relation the question names is the question's own word for it.
    own = rule == "the store's" and asked == "by both, the copy's through the store"
    for part in ({"unmapped": ["2024년 3월 시행"]}, {"conditions": [ONLINE]}):
        known = ruled(parted, BY_THE_STAFF[rule], **part)
        assert answered(known, tables, spec) == (expected, set() if own else PASSED)


def test_a_rule_passed_over_is_said_of_a_store_beside_the_city_of_the_copys():
    """By the staff's store and by the copy's, and by the city, said to be that of the copy's. The
    city was heard as the question's word for the store too, and the rule passed over was not said
    of it: since 2026-12-26 a city names no store (test_named_relations.py). What names the store
    itself still is, in the test above."""
    _, parted, _ = rented()
    city = CITY.model_copy(update={"via": BY_COPY})
    spec = by_store(filters=[], dimensions=[BY_STAFF, BY_THE_COPY, city])
    for part in ({"unmapped": ["2024년 3월 시행"]}, {"conditions": [ONLINE]}):
        read, notes = routed(ruled(parted, STAFFS, **part), spec)
        assert read == spec and {n.code for n in notes} == PASSED
    assert routed(ruled(parted, STAFFS), spec)[0] == spec


def followed(known, start, goal):
    [group] = relationships(known, start, goal)
    assert len(group) > 1
    return [j.id for j in standing_for(known, group)]


def test_what_a_document_says_of_a_stretch_of_the_way_is_followed_on_all_of_it():
    """A payment's store is its rental's; a rental's region is its store's."""
    ends = [
        table("dw.payment", [column("payment_id", "bigint", "identifier")]),
        table("dw.region", [column("region_id", "bigint", "identifier")], role="dimension"),
    ]
    paid = join("dw.payment", "dw.rental", ("rental_id", "rental_id"))
    lies = join("dw.store", "dw.region", ("region_id", "region_id"))
    told, *_ = rented()
    told = told.model_copy(
        update={"tables": [*told.tables, *ends], "joins": [*told.joins, paid, lies]}
    )
    for read, way in ((STAFFS, TO_STORE), (COPYS, BY_COPY)):
        known = ruled(told, read)
        assert followed(known, "dw.rental", "dw.store") == way
        assert followed(known, "dw.payment", "dw.store") == [paid.id, *way]
        assert followed(known, "dw.rental", "dw.region") == [*way, lies.id]
        assert followed(known, "dw.payment", "dw.region") == [paid.id, *way, lies.id]
    # What a document says of other rows says nothing of these.
    copies = COPYS | {"rows": "dw.inventory", "table": "dw.store", "via": [BY_COPY[1]]}
    assert followed(ruled(told, copies), "dw.rental", "dw.store") == BY_COPY
    # Nor does what it says of the way to the staff alone, where nothing says whose store_id
    # theirs is: going by way of the staff is no reason to be followed.
    [concept] = told.concepts
    unkeyed = [b.model_copy(update={"identity": False}) for b in concept.bindings]
    told = told.model_copy(update={"concepts": [concept.model_copy(update={"bindings": unkeyed})]})
    known = ruled(told, STAFFS)
    assert settled(known) == {("dw.rental", "dw.staff"): (TO_STAFF.id,)}
    assert followed(known, "dw.rental", "dw.store") == BY_COPY


def test_a_way_goes_as_the_documents_say_as_far_as_it_can():
    """Once the rows part, the copy's store is another than a document says a rental's is. The
    region it goes on to is still the one another says a store's is, by whichever of two
    columns that hold one: it is offered so beside the staff's."""
    region = table("dw.region", [column("region_id", "bigint", "identifier")], role="dimension")
    lies, sells = (
        join("dw.store", "dw.region", (c, "region_id")).model_copy(update={"id": c})
        for c in ("region_id", "sold_in")
    )
    one = SameRows(
        table="dw.store", other_table="dw.region", paths=[[lies.id], [sells.id]],
        read=[reads((lies,)), reads((sells,))], rows=40, met=40,
    )  # fmt: skip
    _, parted, _ = rented()
    known = parted.model_copy(
        update={
            "tables": [*parted.tables, region],
            "joins": [*parted.joins, lies, sells],
            "same_rows": [one],
        }
    )
    a_store_s = {
        "rows": "dw.store", "table": "dw.region", "column": "region_id", "name": "매장의 지역",
        "via": [sells.id], "concept": "region",
    }  # fmt: skip
    for reads_, goes_on in (([STAFFS], lies.id), ([STAFFS, a_store_s], sells.id)):
        ways = candidate_paths(ruled(known, *reads_), "dw.rental", "dw.region")
        assert set(ways) == {(*TO_STORE, goes_on), (*BY_COPY, goes_on)}
