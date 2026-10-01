"""An answer read from a table another shares its label with says so, naming the other,
from both compilers alike; unless the question's words or a term it used point at the
table read (query/alike_tables.py). Synthetic tables."""

from datetime import UTC, date, datetime

from knoria_core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from knoria_core.query import plan as plan_compiler
from knoria_core.query.compiler import compile_spec
from knoria_core.query.spec import Dimension, Measure, QuerySpec

LABEL = "공통 회원 원장"


def table(name: str, label: str = LABEL) -> TableKnowledge:
    return TableKnowledge(
        id=f"g.{name}", source_id="s", database="g", name=name, role="dimension", label=label,
        columns=[
            ColumnKnowledge(name="uid", type="string", role="identifier"),
            ColumnKnowledge(name="kind", type="string", role="code"),
        ],
    )  # fmt: skip


HOME, REGION, ORDERS = (
    table("game_member_mst"),
    table("game_region_member_mst"),
    table("game_order_mst", label="주문 원장"),
)


def knowing(*terms: TermKnowledge) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[],
        tables=[HOME, REGION, ORDERS], joins=[], code_domains=[], concepts=[], metrics=[],
        terms=list(terms),
    )  # fmt: skip


def members(of: TableKnowledge, used: tuple[str, ...] = (), by_kind: bool = False) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[Measure(table=of.id, aggregation="count_distinct", column="uid", label="회원")],
        dimensions=[Dimension(table=of.id, column="kind", label="유형")] if by_kind else [],
        used_terms=list(used),
    )


def said(known: KnowledgeSnapshot, spec: QuerySpec, question: str) -> list[dict]:
    """The table.alike notes of both compilers, which must be the same."""
    phase1 = [n for n in compile_spec(known, spec, question).notes if n.code == "table.alike"]
    planned = plan_compiler.compile_plan(known, spec, today_is=date(2026, 10, 1), question=question)
    plan = [n for n in planned.notes if n.code == "table.alike"]
    assert phase1 == plan
    return [n.params for n in phase1]


def test_an_answer_from_one_of_two_tables_alike_names_the_other_from_both_compilers():
    assert said(knowing(), members(HOME), "게임 회원 수") == [
        {"table": f"{LABEL} (game_member_mst)", "others": f"{LABEL} (game_region_member_mst)"}
    ]
    # Read as a breakdown too: an order count by a member table's kind.
    by_kind = QuerySpec(
        answerable=True,
        measures=[Measure(table=REGION.id, aggregation="count", label="건수")],
        dimensions=[Dimension(table=REGION.id, column="kind", label="유형")],
    )
    assert said(knowing(), by_kind, "유형별 건수") == [
        {"table": f"{LABEL} (game_region_member_mst)", "others": f"{LABEL} (game_member_mst)"}
    ]


def test_the_question_naming_the_table_read_or_a_term_pointing_at_it_says_nothing():
    # Its name, or a word of it the other's lacks.
    assert said(knowing(), members(HOME), "game_member_mst 회원 수") == []
    assert said(knowing(), members(REGION), "region 회원 수") == []
    home = TermKnowledge(
        term="본가", meaning="본가 회원", refers=[TermRef(table=HOME.id)],
        source="person", added_by="u", added_at=datetime.now(UTC),
    )  # fmt: skip
    assert said(knowing(home), members(HOME, used=("본가",)), "본가 회원 수") == []


def test_the_question_naming_the_other_is_answered_and_said_all_the_same():
    assert said(knowing(), members(HOME), "region 회원 수") == [
        {"table": f"{LABEL} (game_member_mst)", "others": f"{LABEL} (game_region_member_mst)"}
    ]


def test_a_table_no_other_shares_its_label_with_says_nothing():
    assert said(knowing(), members(ORDERS), "주문 원장의 회원 수") == []
