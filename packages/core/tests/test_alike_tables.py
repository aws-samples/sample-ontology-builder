"""An answer read from a table another shares its label with says so, naming the other,
whichever it is read from; unless the question's words or a term it used point at the
table read (query/alike_tables.py). Synthetic tables."""

from datetime import UTC, date, datetime

import pytest

from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.query.plan import compile_plan
from core.query.spec import Dimension, Measure, QuerySpec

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
    """The answer's table.alike notes."""
    planned = compile_plan(known, spec, today_is=date(2026, 10, 1), question=question)
    return [n.params for n in planned.notes if n.code == "table.alike"]


def test_an_answer_from_one_of_two_tables_alike_names_the_other():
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


@pytest.mark.parametrize(
    ("language", "label"),
    [("en", "Show each scope separately"), ("ja", "範囲ごとに表示")],
)
def test_scope_options_translate_host_text_without_changing_references(language, label):
    from core.query.alike_tables import _ask
    from core.query.asked_words import READER

    token = READER.set(language)
    try:
        asked = _ask("회원", [HOME.id, REGION.id], {HOME.id: "본사", REGION.id: "지역"}, each=True)
    finally:
        READER.reset(token)
    assert [o.label for o in asked.options] == ["본사", "지역", label]
    assert [r.table for r in asked.options[-1].refers] == [HOME.id, REGION.id]


@pytest.mark.parametrize(
    ("mark", "question", "named", "read"),
    [
        ("us", "us 고객 수", True, ""),  # Hangul: a Latin two-letter word is an abbreviation
        ("eu", "eu 단말 수", True, ""),
        ("us", "US 리전 단말", True, ""),
        ("us", "Show US device count", True, ""),  # capitals
        ("us", "Give US region device count", True, ""),
        ("us", "SHOW US THE DEVICE COUNT", False, ""),  # all capitals: the case says nothing
        ("us", "Tell us region device totals", False, ""),  # lower case, read as no name
        # Lower case in English: a name where the intent read it as one (stated_scopes).
        ("us", "us devices count", True, "us devices"),
        ("us", "Us device count", True, "Us device"),
        ("eu", "eu devices", True, "eu devices"),
        ("us", "us devices count", False, ""),
        ("us", "show us the device count", False, ""),  # the pronoun: no name read
        ("us", "devices for us", False, "us region"),  # a quote the question does not hold
        ("in", "devices in total", False, ""),
    ],
)
def test_a_two_letter_mark_is_named_where_it_is_written_as_one(mark, question, named, read):
    """A two-letter mark counts written in capitals or in Hangul text; in lower case only
    where the intent read it as a name (a part named, with its quote), never by a list of
    the English words it may be."""
    from core.query.alike_tables import _mentioned
    from core.query.spec import StatedScope
    from core.query.stated_scopes import reading

    scopes = [StatedScope(reading="named", of=mark, kind="part", quote=read)] if read else []
    with reading(scopes):
        assert _mentioned(mark, question.lower(), question) is named


def test_a_lower_case_mark_in_english_is_left_to_the_intent_before_any_spec():
    """ "eu" in an English sentence may be a member's mark or a word: before the intent reads
    it, no early question back is decided on its absence."""
    from core.query.alike_tables import _unread_mark

    assert _unread_mark("eu", "show eu licences")
    assert not _unread_mark("eu", "show EU licences")  # capitals: a mark already
    assert not _unread_mark("eu", "eu 라이선스")  # Hangul: a mark already
    assert not _unread_mark("eu", "show licences")  # not written
