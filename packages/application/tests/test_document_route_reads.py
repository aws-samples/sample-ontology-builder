"""A document's rule of the relation an attribute is read through is kept with that one
relation and the concept it reads; one with no relation or several is not kept."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from application.knowledge.document_definitions import _of_reads
from core.knowledge.definition_structure import (
    DefinedCondition,
    ReadThrough,
    StructuredDefinition,
)
from core.knowledge.document_definitions import DocumentDefinition
from core.query.plan import PlanRefusal, compile_plan
from core.query.route_rules import routed
from core.query.spec import Condition

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_query_semantics import _ran, column, join, table
from test_route_rules import TO_STAFF, by_store, knowledge
from test_same_rows import filled, measured

RULE = DocumentDefinition(
    word="", meaning="대여와 결제의 지점은 처리한 직원의 소속 매장으로 본다.", kind="definition",
    document_id="doc", document_name="운영 지표 정의서",
)  # fmt: skip


def structure(table="dw.staff"):
    read = ReadThrough(rows="dw.rental", table=table, column="store_id", name="대여의 지점")
    return StructuredDefinition(mapped=True, reads=[read])


def test_a_read_with_one_relation_is_kept_with_it_and_its_concept():
    kept = _of_reads(knowledge(rule=False), RULE, structure())
    assert kept.word == "대여의 지점" and kept.usable
    [read] = kept.structure["reads"]
    assert (read["via"], read["concept"]) == ([TO_STAFF.id], "store")


def test_a_read_of_several_relations_or_of_no_concept_is_not_kept():
    two = knowledge(
        rule=False,
        joins=[
            TO_STAFF,
            join("dw.rental", "dw.staff", ("inventory_id", "staff_id")),
        ],
    )
    assert _of_reads(two, RULE, structure()) == RULE
    assert _of_reads(knowledge(rule=False), RULE, structure(table="dw.rental")) == RULE


def test_of_several_relations_the_one_through_the_table_the_rule_names_is_kept():
    """The rented copy's store and the staff's store both reach the store table: the rule
    says the staff's (처리한 직원), and the staff table is the one its words name."""
    known = knowledge(rule=False)
    named = known.model_copy(
        update={
            "tables": [
                t.model_copy(update={"description": "대여를 처리한 직원"})
                if t.id == "dw.staff"
                else t
                for t in known.tables
            ]
        }
    )
    kept = _of_reads(named, RULE, structure(table="dw.store"))
    [read] = kept.structure["reads"]
    assert read["via"] == [TO_STAFF.id, "dw.staff->dw.store"] and read["concept"] == "store"
    # Words that name neither relation's table keep it unread.
    vague = RULE.model_copy(update={"meaning": "대여의 지점은 매장으로 본다."})
    assert _of_reads(known, vague, structure(table="dw.store")) == vague


def test_a_rule_keeps_the_reads_it_resolves_and_leaves_the_others_out():
    both = structure().model_copy(
        update={
            "reads": [
                *structure().reads,
                ReadThrough(rows="dw.rental", table="dw.rental", column="store_id", name="x"),
            ]
        }
    )
    kept = _of_reads(knowledge(rule=False), RULE, both)
    assert [r["name"] for r in kept.structure["reads"]] == ["대여의 지점"]


def test_a_relation_the_rows_words_also_rank_is_no_rival_of_the_one_the_rule_names():
    """The rule's own rows (대여) rank the rented copy's table too: the staff table, named
    by 처리한 직원, is well ahead of it, and taken."""
    known = knowledge(rule=False)
    described = {"dw.staff": "대여를 처리한 직원, 직원의 소속 매장", "dw.inventory": "대여 재고"}
    named = known.model_copy(
        update={
            "tables": [
                t.model_copy(update={"description": described[t.id]}) if t.id in described else t
                for t in known.tables
            ]
        }
    )
    kept = _of_reads(named, RULE, structure(table="dw.store"))
    [read] = kept.structure["reads"]
    assert read["via"] == [TO_STAFF.id, "dw.staff->dw.store"]


# ---- relations that reach one row so far (plan/same_rows.py) ------------------------------

SAID = {"dw.staff": "대여를 처리한 직원, 직원의 소속 매장", "dw.inventory": "대여 재고"}
KEYS = {
    "dw.rental": "rental_id", "dw.inventory": "inventory_id", "dw.staff": "staff_id",
    "dw.store": "store_id",
}  # fmt: skip


def ready(known):
    """The tables as an analysis leaves them: each key checked, each table described."""
    return known.model_copy(
        update={
            "tables": [
                t.model_copy(
                    update={
                        "description": SAID.get(t.id, t.description),
                        "key_columns": [KEYS[t.id]],
                    }
                )
                for t in known.tables
            ],
            "joins": [
                j.model_copy(update={"parent_unique": True, "coverage": 1.0}) for j in known.joins
            ],
        }
    )


def one_so_far():
    """Each store's copies are rented out by its own staff: the store of the copy and of the
    staff is one, of 400 rentals. Then the staff of store 1 rents out 50 copies of store 2."""
    known = ready(knowledge(rule=False))
    rows = {
        "dw.rental": [(i, i % 80, i % 40) for i in range(400)],
        "dw.inventory": [(i, i % 40) for i in range(80)],
        "dw.staff": [(i, i % 40) for i in range(40)],
        "dw.store": [(i,) for i in range(40)],
    }
    told = measured(known, rows)
    assert len(told.same_rows) == 1
    later = {**rows, "dw.rental": [*rows["dw.rental"], *((1000 + i, 2, 1) for i in range(50))]}
    return known, told, rows, later


def with_rule(known, kept):
    known = known.model_copy()
    known._document_definitions = [
        SimpleNamespace(
            usable=kept.usable, structure=kept.structure, document_name="운영 지표 정의서",
            document_id="doc",
        )
    ]  # fmt: skip
    return known


def rentals_of_store_1(known, rows, *beside, **condition):
    asked = Condition(
        **{"table": "dw.store", "column": "store_id", "op": "=", "value": "1"} | condition
    )
    spec, notes = routed(known, by_store(filters=[asked, *beside]))
    planned = compile_plan(known, spec)
    [(n,)] = _ran(filled(known, rows), planned.sql)
    return n, [m.code for m in (*notes, *planned.notes)]


def test_a_rule_is_kept_with_the_relation_it_names_though_another_reaches_the_same_row_so_far():
    known, told, rows, later = one_so_far()
    for knowledge_ in (known, told):
        kept = _of_reads(knowledge_, RULE, structure(table="dw.store"))
        [read] = kept.structure["reads"]
        assert read["via"] == [TO_STAFF.id, "dw.staff->dw.store"]
    # What the document says is counted after the rows part: 60 by the staff's store, 10 by the
    # copy's. Of a condition on the copy's store, and of one on the store itself that names no
    # relation.
    for asked in ({"table": "dw.inventory"}, {}):
        for held, n in ((rows, 10), (later, 60)):
            counted = rentals_of_store_1(with_rule(told, kept), held, **asked)
            assert counted == (n, ["document.route"])
    # The next analysis finds them two. The copy's store is still read as the document says; of
    # the store named by no relation the person is asked, the rule being approved by no one.
    parted = measured(known, later)
    assert parted.same_rows == []
    now = with_rule(parted, kept)
    assert rentals_of_store_1(now, later, table="dw.inventory") == (60, ["document.route"])
    with pytest.raises(PlanRefusal, match=r"path\.ambiguous"):
        rentals_of_store_1(now, later)


LATER = {"table": "dw.rental", "column": "rental_id", "op": ">=", "value": "1000"}


@pytest.mark.parametrize(
    "some", [{"conditions": [DefinedCondition(**LATER)]}, {"unmapped": ["온라인 대여"]}]
)
def test_a_rule_of_some_rows_is_kept_with_what_says_which_and_applied_to_those_alone(some):
    """ "온라인 대여의 지점은 처리한 직원의 소속 매장": kept as it was read, for a person to see.
    A question on every rental is read as with no rule, and says so (2026-12-25). One that counts
    those rows alone is read by it, where the rule's conditions say which they are."""
    known, told, _, later = one_so_far()
    read = structure(table="dw.store").model_copy(update=some)
    kept = _of_reads(known, RULE, read)
    assert kept.usable and all(kept.structure[part] for part in some)
    copys, passed = {"table": "dw.inventory"}, "document.route_partial"
    of_those = (50, ["document.route"]) if "conditions" in some else (0, [passed])
    for knowledge_ in (known, told):
        now = with_rule(knowledge_, kept)
        assert rentals_of_store_1(now, later, **copys) == (10, [passed])
        assert rentals_of_store_1(now, later, Condition(**LATER), **copys) == of_those
    assert rentals_of_store_1(with_rule(told, kept), later) == (10, [passed, "join.same_rows"])
    with pytest.raises(PlanRefusal, match=r"path\.ambiguous"):
        rentals_of_store_1(with_rule(known, kept), later)


def test_a_rule_whose_words_name_neither_of_two_roles_is_not_kept_though_they_are_one_so_far():
    """The clerk who handled a rental and the one who approved it: both are the staff table,
    and nothing of the rule's words says which column is which."""
    clerks = [column(n, "bigint", "identifier") for n in ("rental_id", "handler_id", "approver_id")]
    known = knowledge(
        rule=False,
        joins=[
            join("dw.rental", "dw.staff", (name, "staff_id")).model_copy(update={"id": name})
            for name in ("handler_id", "approver_id")
        ]
        + [join("dw.staff", "dw.store", ("store_id", "store_id"))],
    )
    known.tables = [table("dw.rental", clerks) if t.id == "dw.rental" else t for t in known.tables]
    known = ready(known)
    rows = {
        "dw.rental": [(i, i % 40, i % 40) for i in range(400)],
        "dw.staff": [(i, i % 40) for i in range(40)],
        "dw.store": [(i,) for i in range(40)],
    }
    told = measured(known, rows)
    assert [sorted(f.paths) for f in told.same_rows] == [[["approver_id"], ["handler_id"]]]
    for who in ("처리한", "승인한"):
        rule = RULE.model_copy(
            update={"meaning": f"대여의 지점은 {who} 직원의 소속 매장으로 본다."}
        )
        for knowledge_ in (known, told):
            assert _of_reads(knowledge_, rule, structure()) == rule
    # So it is asked which is meant once the rows part.
    rows["dw.rental"] += [(1000 + i, 1, 2) for i in range(50)]
    with pytest.raises(PlanRefusal, match=r"path\.ambiguous"):
        rentals_of_store_1(measured(known, rows), rows)
