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
