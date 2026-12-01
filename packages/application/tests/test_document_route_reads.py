"""A document's rule of the relation an attribute is read through is kept with that one
relation and the concept it reads; one with no relation or several is not kept."""

import sys
from pathlib import Path

from application.knowledge.document_definitions import _of_reads
from core.knowledge.definition_structure import ReadThrough, StructuredDefinition
from core.knowledge.document_definitions import DocumentDefinition

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_query_semantics import join
from test_route_rules import TO_STAFF, knowledge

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
