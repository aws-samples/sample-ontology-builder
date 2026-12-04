"""A word a document defines as a list of figures (핵심 지표는 매출, 대여 건수, 미반납 건수이다)
is read as those figures: each the metric it names, or the document's own definition of it;
a question saying the word is read with a term naming each (2026-12-02: the word was asked
back as "no such figure", the document's list unread)."""

import sys
from pathlib import Path

from application.knowledge.document_definitions import by_members
from core.knowledge.definition_structure import DefinedCondition, StructuredDefinition
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import MetricKnowledge
from core.query.definition_choice import document_terms, used_definition_notes

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_query_semantics import column, snapshot, table

PAYMENT = table("dw.payment", [column("amount", "decimal", "measure")])
RENTAL = table(
    "dw.rental",
    [column("rental_id", "bigint", "identifier"), column("return_date", "timestamp", "time")],
)


def metric(id_, label, table_id, aggregation, target=None, synonyms=()):
    return MetricKnowledge(
        id=id_,
        name=id_,
        label=label,
        table=table_id,
        aggregation=aggregation,
        target_column=target,
        time_column=None,
        synonyms=list(synonyms),
    )


REVENUE = metric("revenue", "총 결제 금액", "dw.payment", "sum", "amount", synonyms=["매출"])
RENTALS = metric("rentals", "대여 건수", "dw.rental", "count")
KNOWN = snapshot([PAYMENT, RENTAL], metrics=[REVENUE, RENTALS])


def said(word, meaning, **extra) -> DocumentDefinition:
    return DocumentDefinition(
        word=word,
        meaning=meaning,
        kind="metric",
        document_id="doc",
        document_name="지표 정의서",
        **extra,
    )


UNRETURNED = said(
    "미반납 건수",
    "미반납 건수는 반납일이 비어 있는 대여의 수이다.",
    usable=True,
    structure=StructuredDefinition(
        mapped=True,
        table="dw.rental",
        conditions=[
            DefinedCondition(table="dw.rental", column="return_date", op="is null", value=[])
        ],
    ).model_dump(mode="json"),
)
# The reading model lists the items (StatementShape.items: extract.shape_of keeps those
# the statement holds); the definition carries them.
KEY = said(
    "핵심 지표",
    "핵심 지표는 매출, 대여 건수, 미반납 건수이다.",
    negated=False,
    items=["매출", "대여 건수", "미반납 건수"],
)


def test_a_list_of_figures_is_read_as_each_metric_or_the_documents_own_definition():
    read = by_members(KNOWN, KEY, [KEY, UNRETURNED])
    assert read.usable and read.members == [
        {"word": "매출", "metric": "revenue"},
        {"word": "대여 건수", "metric": "rentals"},
        {"word": "미반납 건수", "definition": "미반납 건수"},
    ]


def test_a_list_naming_no_figure_or_turning_around_is_left_as_it_was():
    assert by_members(KNOWN, KEY, [KEY]) == KEY  # 미반납 건수: no metric, no definition
    other = said(
        "기타 지표",
        "기타 지표는 매출, 대여 건수를 제외한 나머지이다.",
        negated=True,
        items=["매출", "대여 건수"],
    )
    assert by_members(KNOWN, other, [other, UNRETURNED]) == other
    one = said("대표 지표", "대표 지표는 매출이다.", negated=False, items=["매출"])
    assert by_members(KNOWN, one, [one]) == one
    # Of no shape read (an analysis before the reading said it): its words only.
    unread = KEY.model_copy(update={"negated": None})
    assert by_members(KNOWN, unread, [unread, UNRETURNED]) == unread


def test_a_question_saying_the_word_is_read_with_a_term_naming_each_figure():
    held = KNOWN.model_copy()
    held._document_definitions = [by_members(KNOWN, KEY, [KEY, UNRETURNED]), UNRETURNED]
    [term] = [t for t in document_terms(held, "지난달 핵심 지표 알려줘") if t.term == "핵심 지표"]
    assert (
        "지표 revenue(총 결제 금액)" in term.meaning and "지표 rentals(대여 건수)" in term.meaning
    )
    assert "반납일이 비어 있는 대여" in term.meaning and "수치 3개" in term.meaning
    assert {r.table for r in term.refers} == {"dw.payment", "dw.rental"}
    assert term.source == "document:doc"
    [note] = [
        n
        for n in used_definition_notes(held, "지난달 핵심 지표 알려줘")
        if n.params["word"] == "핵심 지표"
    ]
    assert note.params["document"] == "지표 정의서"
    assert not [t for t in document_terms(held, "지난달 매출은?") if t.term == "핵심 지표"]


GENRE = table("dw.category", [column("name", "string", "dimension")])
MAIN = DocumentDefinition(
    word="주요 장르",
    meaning="주요 장르는 Action, Comedy, Drama, Family이다.",
    document_id="doc",
    usable=True,
    structure=StructuredDefinition(
        mapped=True,
        table="dw.category",
        conditions=[
            DefinedCondition(
                table="dw.category",
                column="name",
                op="in",
                value=["Action", "Comedy", "Drama", "Family"],
            )
        ],
    ).model_dump(mode="json"),
)


def test_the_rest_of_another_definition_is_read_as_its_condition_turned():
    from application.knowledge.document_definitions import by_complement

    rest = DocumentDefinition(
        word="기타 장르",
        meaning="기타 장르는 주요 장르를 제외한 나머지 장르를 묶어 보고하는 분류이다.",
        document_id="doc",
        negated=True,
        complement_of="주요 장르",
    )
    known = snapshot([GENRE])
    read = by_complement(known, rest, [MAIN, rest])
    assert read.usable
    [condition] = read.structure["conditions"]
    assert condition["op"] == "not in" and condition["value"] == [
        "Action",
        "Comedy",
        "Drama",
        "Family",
    ]
    # The rest of a word no definition of the document reads whole, or of none (its
    # reading said no rest): left as it was.
    other = rest.model_copy(update={"complement_of": "주요 지표"})
    assert by_complement(known, other, [MAIN, other]) == other
    plain = rest.model_copy(
        update={"meaning": "기타 장르는 주요 장르와 함께 본다.", "complement_of": ""}
    )
    assert by_complement(known, plain, [MAIN, plain]) == plain


def test_the_rest_of_another_definition_is_read_so_whatever_structure_the_model_gave():
    from application.knowledge.document_definitions import by_complement

    misread = DocumentDefinition(
        word="기타 장르", meaning="주요 장르 외의 나머지 장르는 '기타 장르'로 묶어 보고한다.",
        document_id="doc", usable=True, negated=True, complement_of="주요 장르",
        structure=StructuredDefinition(mapped=True, table="dw.category").model_dump(mode="json"),
    )  # fmt: skip
    read = by_complement(snapshot([GENRE]), misread, [MAIN, misread])
    [condition] = read.structure["conditions"]
    assert condition["op"] == "not in" and read.usable
