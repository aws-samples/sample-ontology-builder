"""A document's definition of a word compared with a metric by structure
(knowledge/definition_structure.py), and, while a confirmed conflict is undecided, asked
back when a question computes the conflicting figure (query/definition_choice.py).
Synthetic tables and documents."""

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

from core.analysis.interpret import Filter
from core.knowledge.definition_structure import (
    DefinedCondition,
    RelatedRows,
    StructuredDefinition,
    as_metric,
    compare,
    measured,
    measurement,
    rivals,
    tables_holding,
    within,
)
from core.knowledge.document_definitions import (
    DocumentDefinition,
    canonical,
    defined_by,
    for_questions,
    named,
    still_held,
)
from core.knowledge.model import Concept, KnowledgeSnapshot, MetricKnowledge
from core.query.definition_choice import definition_choice, document_definition_notes
from core.query.spec import Measure, QuerySpec
from core.query.terms import term_from_option

VENDOR = table(
    "shop.vendor",
    [
        column("vendor_id", "string", "identifier"),
        column("active_flag", "string", "code", values=["true", "false"]),
        column("preferred", "string", "code", values=["true", "false"]),
    ],
    role="dimension",
    grain_columns=["vendor_id"],
    label="공급업체",
)
HEADER = table(
    "shop.po_header",
    [
        column("po_id", "string", "identifier"),
        column("vendor_id", "string", "identifier"),
        column("status", "string", "code", values=["1", "2", "3", "4"]),
        column("sub_total", "double", "measure", label="소계"),
        column("total_due", "double", "measure", label="총액"),
        column("order_date", "date", "time"),
    ],
    grain_columns=["po_id"],
)
DETAIL = table(
    "shop.po_detail",
    [column("po_id", "string", "identifier"), column("line_total", "double", "measure")],
)


def metric(table_id, name, label, aggregation, target, filters=(), synonyms=()):
    return MetricKnowledge(
        id=f"{table_id}.{name}",
        name=name,
        label=label,
        synonyms=list(synonyms),
        table=table_id,
        aggregation=aggregation,
        target_column=target,
        filters=list(filters),
        time_column=None,
    )


TRUE = "true"
ACTIVE = metric(
    "shop.vendor", "active", "활성 공급업체 수", "count_distinct", "vendor_id",
    [Filter(column="active_flag", op="=", value=TRUE)],
)  # fmt: skip
PREFERRED = metric(
    "shop.vendor", "preferred", "우선 공급업체 수", "count_distinct", "vendor_id",
    [Filter(column="preferred", op="=", value=TRUE)],
)  # fmt: skip
LINES = metric(
    "shop.po_detail", "lines", "총 구매 금액", "sum", "line_total", synonyms=["구매 금액 합계"]
)
TOTAL_DUE = metric("shop.po_header", "total_due", "총 결제 금액", "sum", "total_due")
TOTAL_DUE_TOO = metric("shop.po_header", "total_due_2", "구매 총액", "sum", "total_due")
SUBTOTAL = metric("shop.po_header", "subtotal", "소계 합계", "sum", "sub_total")


def known(*metrics: MetricKnowledge) -> KnowledgeSnapshot:
    found = snapshot(
        [VENDOR, HEADER, DETAIL],
        joins=[
            join("shop.po_header", "shop.vendor", ("vendor_id", "vendor_id")),
            join("shop.po_detail", "shop.po_header", ("po_id", "po_id")),
        ],
        metrics=list(metrics or (ACTIVE, PREFERRED, LINES, TOTAL_DUE, TOTAL_DUE_TOO, SUBTOTAL)),
    )
    vendor = Concept(
        name="vendor", label="공급업체", synonyms=["공급사"], identifiers=["shop.vendor.vendor_id"]
    )
    return found.model_copy(update={"concepts": [vendor]})


def cond(table_id, col, value, op="="):
    return DefinedCondition(table=table_id, column=col, op=op, value=value)


VENDORS_COUNTED = {"table": "shop.vendor", "aggregation": "count_distinct", "column": "vendor_id"}
# "우선 공급사 표시가 된 공급사": the same flag, in words.
PREFERRED_DOC = StructuredDefinition(
    mapped=True, **VENDORS_COUNTED, conditions=[cond("shop.vendor", "preferred", "TRUE")]
)
# "사용 상태(Active)이고 최근 6개월 이내 발주가 1건 이상": a condition the metric lacks.
ACTIVE_DOC = StructuredDefinition(
    mapped=True,
    **VENDORS_COUNTED,
    conditions=[cond("shop.vendor", "active_flag", TRUE)],
    related_rows=[RelatedRows(table="shop.po_header", within_days=180, time_column="order_date")],
)
SUBTOTAL_DOC = StructuredDefinition(
    mapped=True, table="shop.po_header", aggregation="sum", column="sub_total"
)


def test_a_word_is_matched_as_the_knowledge_names_its_subject():
    canon = canonical(known())
    assert named("활성 공급사", "활성 공급업체 수", canon)  # one concept's synonyms, a count
    assert named("Active vendor", "active vendors")
    assert not named("활성 공급사", "활성 공급업체 비율", canon)  # another figure of them
    assert not named("공급사", "활성 공급업체 수", canon)  # a word before it


def test_the_same_definition_in_other_words_is_equivalent():
    assert compare(PREFERRED_DOC, PREFERRED).outcome == "equivalent"


def test_a_condition_added_or_changed_or_another_function_is_different():
    found = compare(ACTIVE_DOC, ACTIVE)
    assert found.outcome == "different" and "최근 180일" in found.reason
    changed = PREFERRED_DOC.model_copy(
        update={"conditions": [cond("shop.vendor", "preferred", "false")]}
    )
    assert compare(changed, PREFERRED).outcome == "different"
    rows = PREFERRED_DOC.model_copy(update={"aggregation": "count"})
    assert compare(rows, PREFERRED).outcome == "different"


def test_a_definition_not_mapped_whole_is_pending_and_never_matched_by_a_guess():
    unmapped = StructuredDefinition(mapped=False, unmapped=["신용 심사 통과"], **VENDORS_COUNTED)
    assert compare(unmapped, ACTIVE).outcome == "pending"
    guessed = StructuredDefinition(
        mapped=True, **VENDORS_COUNTED, conditions=[cond("shop.vendor", "credit_ok", TRUE)]
    )
    held = within(known(), ["shop.vendor"], guessed)
    assert not held.mapped and compare(held, ACTIVE).outcome == "pending"


def test_one_function_and_conditions_over_another_column_is_measured():
    assert compare(SUBTOTAL_DOC, LINES).outcome == "measure"
    assert compare(SUBTOTAL_DOC, SUBTOTAL).outcome == "equivalent"
    # The figures a question may answer the word with besides those it names.
    assert {m.id for m in rivals(known(), SUBTOTAL_DOC, [LINES.id])} == {
        TOTAL_DUE.id,
        TOTAL_DUE_TOO.id,
        SUBTOTAL.id,
    }
    equal = measured(compare(SUBTOTAL_DOC, LINES), (455_589.8, 455_589.8))
    assert equal.outcome == "equivalent" and "같습니다" in equal.reason
    apart = measured(compare(SUBTOTAL_DOC, TOTAL_DUE), (455_589.8, 503_426.7))
    assert apart.outcome == "different" and apart.measured == (455_589.8, 503_426.7)
    assert measured(compare(SUBTOTAL_DOC, LINES), None).outcome == "pending"


def test_the_two_figures_are_counted_by_the_plan_over_every_row():
    found = measurement(known(), as_metric(SUBTOTAL_DOC, LINES), LINES)
    assert found is not None
    sql, read = found
    assert 'SUM(t0."sub_total")' in sql and 'SUM(t1."line_total")' in sql
    assert read([["10.5", "10.5"]]) == (10.5, 10.5)


def held(**update) -> DocumentDefinition:
    base = DocumentDefinition(
        word="활성 공급사",
        meaning="사용 상태이고 최근 6개월 이내 발주가 있는 공급사",
        document_id="doc",
        document_name="공급사 평가 기준.pdf",
        metrics=[ACTIVE.id],
        structure=ACTIVE_DOC.model_dump(mode="json"),
    )
    return base.model_copy(update=update)


def counted(metric_id) -> QuerySpec:
    return QuerySpec(answerable=True, measures=[Measure(metric=metric_id, label="값")])


def with_held(data: KnowledgeSnapshot, *definitions: DocumentDefinition) -> KnowledgeSnapshot:
    data._document_definitions = list(definitions)
    return data


def test_a_confirmed_conflict_is_asked_and_the_choice_is_learned():
    data = with_held(known(), held())
    asking = definition_choice(data, counted(ACTIVE.id), "활성 공급사는 몇 곳이야?")
    assert asking is not None and asking.kind == "choice" and asking.term == "활성 공급사"
    document, data_option = asking.options
    assert document.label == "문서의 정의 (공급사 평가 기준.pdf)"
    assert data_option.label.startswith("활성 공급업체 수")
    term = term_from_option(asking, document, source="conversation:c", added_by="alice")
    taught = data.model_copy(update={"terms": [term]})
    assert definition_choice(taught, counted(ACTIVE.id), "활성 공급사는 몇 곳이야?") is None


def test_a_question_held_to_one_of_what_a_figure_counts_is_no_computing_of_that_figure():
    """Held to one vendor (vendor_id = …), a question computing another figure is no count
    of vendors: the definition of 활성 공급사 is not asked of it (2026-11-30: one customer's
    update rate was asked which definition of 캠페인, a count of customers)."""
    from core.query.spec import Condition

    data = with_held(known(), held())
    other = QuerySpec(
        answerable=True,
        measures=[Measure(metric=PREFERRED.id, label="값")],
        filters=[Condition(table="shop.vendor", column="vendor_id", op="=", value="V1")],
    )
    assert definition_choice(data, other, "V1 활성 공급사의 우선 공급업체 수는?") is None


@pytest.mark.parametrize(
    ("language", "label"), [("en", "Document definition"), ("ja", "文書の定義")]
)
def test_document_definition_choice_translates_only_the_host_label(language, label):
    from core.query.asked_words import READER

    data = with_held(known(), held())
    original = definition_choice(data, counted(ACTIVE.id), "활성 공급사는 몇 곳이야?")
    token = READER.set(language)
    try:
        localized = definition_choice(data, counted(ACTIVE.id), "활성 공급사는 몇 곳이야?")
    finally:
        READER.reset(token)
    assert localized.options[0].label == f"{label} (공급사 평가 기준.pdf)"
    assert localized.options[0].description == original.options[0].description
    assert localized.options[0].meaning == original.options[0].meaning


def test_options_differ_in_their_answers():
    # 구매 금액: the document's 소계 is the lines' sum (measured equal); 총액 is apart,
    # written as two metrics of one structure.
    amount = held(
        word="구매 금액",
        meaning="세금·운임을 뺀 소계",
        metrics=[TOTAL_DUE.id, TOTAL_DUE_TOO.id],
        equivalent=[LINES.id, SUBTOTAL.id],
        structure=SUBTOTAL_DOC.model_dump(mode="json"),
    )
    data = with_held(known(), amount)
    both = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric=TOTAL_DUE.id, label="a"),
            Measure(metric=TOTAL_DUE_TOO.id, label="b"),
        ],
    )
    asking = definition_choice(data, both, "2025년 7월 공급사별 구매 금액 상위 5곳")
    assert asking is not None
    labels = [o.label.split(" (")[0] for o in asking.options]
    assert labels == ["문서의 정의", "총 결제 금액"]
    assert "총 구매 금액" in asking.options[0].description  # said with the document's
    # A spec computing the document's figure (the lines' sum, the subtotal) answers.
    assert definition_choice(data, counted(LINES.id), "구매 금액 상위 5곳") is None
    by_column = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="shop.po_header", column="total_due", aggregation="sum", label="a")
        ],
    )
    assert definition_choice(data, by_column, "구매 금액 상위 5곳") is not None


def test_an_equivalent_or_pending_definition_answers_and_a_pending_one_says_so():
    equivalent = held(word="우선 공급사", metrics=[], equivalent=[PREFERRED.id])
    pending = held(metrics=[], pending=[ACTIVE.id], structure=None)
    data = with_held(known(), equivalent, pending)
    assert definition_choice(data, counted(PREFERRED.id), "우선 공급사는 몇 곳?") is None
    assert definition_choice(data, counted(ACTIVE.id), "활성 공급사는 몇 곳?") is None
    [said] = document_definition_notes(data, counted(ACTIVE.id), "활성 공급사는 몇 곳?")
    assert said.code == "figure.document_definition" and "공급사 평가 기준.pdf" in said.text
    assert document_definition_notes(data, counted(PREFERRED.id), "우선 공급사는 몇 곳?") == []


def test_a_metric_changed_to_the_documents_definition_holds_it_no_longer():
    data = known()
    assert [d.metrics for d in still_held(data, [held()])] == [[ACTIVE.id]]
    assert still_held(data.model_copy(update={"metrics": [PREFERRED]}), [held()]) == []
    preferred = held(metrics=[PREFERRED.id], structure=PREFERRED_DOC.model_dump(mode="json"))
    assert still_held(data, [preferred]) == []  # by structure, the same


def test_through_the_answer_the_question_is_asked_back_before_any_sql():
    from test_query import FakeModel

    from core.analysis.athena import QueryResult
    from core.query.answer import answer

    ran: list[str] = []

    def asked(data: KnowledgeSnapshot, question: str, spec: QuerySpec):
        return answer(
            question, data, client=FakeModel(spec.model_dump(mode="json")), model_id="m",
            run_sql=lambda sql, *a: ran.append(sql) or QueryResult(["m0"], [["100"]], 0),
            today=date(2026, 10, 21),
        )  # fmt: skip

    back = asked(with_held(known(), held()), "활성 공급사는 몇 곳이야?", counted(ACTIVE.id))
    assert back.status == "needs_clarification" and back.sql == "" and ran == []
    pending = held(metrics=[], pending=[ACTIVE.id], structure=None)
    noted = asked(with_held(known(), pending), "활성 공급사는 몇 곳이야?", counted(ACTIVE.id))
    assert noted.status == "answered", noted.message
    assert "figure.document_definition" in {n.code for n in noted.notes}
    assert asked(known(), "활성 공급사는 몇 곳이야?", counted(ACTIVE.id)).status == "answered"


# "불합격 수량이 발주 수량의 5%를 넘는 구매오더 품목은 품질 이슈 건": a classification
# of no metric's word, read as a comparison of two columns of a line.
QUALITY = table(
    "shop.po_line",
    [
        column("line_id", "string", "identifier"),
        column("order_qty", "double", "measure", label="발주 수량"),
        column("rejected_qty", "double", "measure", label="불합격 수량"),
    ],
)


def quality_held() -> DocumentDefinition:
    from core.knowledge.definition_structure import ColumnComparison

    structure = StructuredDefinition(
        mapped=True,
        table="shop.po_line",
        aggregation="count",
        comparisons=[
            ColumnComparison(
                table="shop.po_line", column="rejected_qty", op=">", factor=0.05, other="order_qty"
            )
        ],
    )
    return DocumentDefinition(
        word="품질 이슈 건",
        meaning="입고 시 불합격 수량이 발주 수량의 5%를 넘는 구매오더 품목",
        document_id="doc",
        document_name="공급사 평가 기준.pdf",
        usable=True,
        structure=structure.model_dump(mode="json"),
    )


def test_a_rule_of_no_metric_is_read_as_the_documents_term_and_said():
    from core.query.definition_choice import (
        compares_columns,
        document_terms,
        used_definition_notes,
    )

    data = with_held(snapshot([QUALITY]), quality_held())
    [term] = document_terms(data, "품질 이슈가 있는 구매 상세 건은?")
    assert term.term == "품질 이슈 건" and term.meaning.startswith("자료 기준(미승인)")
    assert "rejected_qty(불합격 수량) > 0.05 * order_qty(발주 수량)" in term.meaning
    assert {(r.table, r.column) for r in term.refers} == {
        ("shop.po_line", "order_qty"),
        ("shop.po_line", "rejected_qty"),
    }
    assert term.source == "document:doc"
    # No condition of a spec compares two columns: a later path, writing SQL, answers.
    assert compares_columns(data, "품질 이슈가 있는 구매 상세 건은?")
    assert not compares_columns(data, "구매 상세 건은?")
    [said] = used_definition_notes(data, "품질 이슈 건 몇 개?")
    assert said.code == "figure.document_definition_used" and "미승인" in said.text
    # Read in as a term of the question, it still stands for the document's definition.
    read_in = data.model_copy(update={"terms": [term]})
    assert compares_columns(read_in, "품질 이슈 건 몇 개?")


def test_through_the_answer_the_spec_path_hands_the_rule_to_a_later_path():
    from test_query import FakeModel

    from core.analysis.athena import QueryResult
    from core.query.answer import answer

    data = with_held(snapshot([QUALITY]), quality_held())
    approximated = QuerySpec(
        answerable=True,
        measures=[Measure(table="shop.po_line", column="line_id", aggregation="count", label="n")],
    )
    found = answer(
        "품질 이슈 건 몇 개?", data, client=FakeModel(approximated.model_dump(mode="json")),
        model_id="m", run_sql=lambda *a: QueryResult(["m0"], [["1"]], 0), today=date(2026, 10, 21),
    )  # fmt: skip
    assert found.sql == ""  # never the spec's approximation (every line)
    [fell] = found.fallthrough
    # Coded by the gate that stepped aside, told from a writer's own refusal of a shape.
    assert (fell.shape, fell.code) == (
        "definition.column_comparison",
        "gate.definition.column_comparison",
    )


def test_a_comparison_names_only_columns_the_catalog_has():
    from core.knowledge.definition_structure import ColumnComparison

    guessed = StructuredDefinition(
        mapped=True,
        table="shop.po_line",
        aggregation="count",
        comparisons=[
            ColumnComparison(table="shop.po_line", column="rejected_qty", op=">", other="received")
        ],
    )
    assert not within(snapshot([QUALITY]), ["shop.po_line"], guessed).mapped


def test_numbers_are_compared_by_their_exact_value():
    """1000001 and 1000002, both formatted 1e+06 through a float, are two definitions:
    the data counts 2 rows and 1."""
    from core.analysis.interpret import Filter
    from core.knowledge.definition_structure import (
        DefinedCondition,
        StructuredDefinition,
        compare,
    )
    from core.knowledge.model import MetricKnowledge

    def high(value):
        return MetricKnowledge(
            id="m",
            name="high",
            label="High",
            table="shop.orders",
            aggregation="count",
            target_column=None,
            time_column=None,
            filters=[Filter(column="amount", op=">=", value=value)],
        )

    def document(value):
        return StructuredDefinition(
            mapped=True,
            table="shop.orders",
            aggregation="count",
            conditions=[
                DefinedCondition(table="shop.orders", column="amount", op=">=", value=value)
            ],
        )

    assert compare(document("1000002"), high("1000001")).outcome != "equivalent"
    # The same value written otherwise is still one.
    assert compare(document("1e6"), high("1000000.0")).outcome == "equivalent"
    assert compare(document("4.0"), high("4")).outcome == "equivalent"


def test_a_documents_word_said_spaced_otherwise_is_shown_in_the_prompt_with_its_table():
    """ "품질이슈 건" in the document, "품질 이슈 건" in the question: the definition is read
    for the question (its word found however it is spaced), and the prompt's detail keeps
    it with its table, which a match of the word as written would leave out."""
    from core.query.definition_choice import document_terms
    from core.query.prompt_knowledge import detail, needed_tables

    data = with_held(snapshot([QUALITY]), quality_held().model_copy(update={"word": "품질이슈 건"}))
    question = "품질 이슈 건 몇 개야?"
    [term] = document_terms(data, question)
    read_in = data.model_copy(update={"terms": [term]})
    assert [t.term for t in detail(read_in, [], question).terms] == ["품질이슈 건"]
    assert "shop.po_line" in needed_tables(read_in, [], question)
    # A person's term is shown only where the question names it, as before.
    own = term.model_copy(update={"added_by": "alice", "term": "다른 말"})
    assert detail(data.model_copy(update={"terms": [own]}), [], question).terms == []


def test_a_question_back_about_a_term_offers_the_document_definition_it_is_about():
    """ "품질 문제 상세" is no document's word, but the document's 품질 이슈 건 says what it is
    about (two of its words): offered first, as the document's, never applied; a term of
    other words is offered none."""
    from core.query.answer import Answer, _asked_back
    from core.query.definition_choice import document_options
    from core.query.spec import Clarification, Option

    data = with_held(snapshot([QUALITY]), quality_held())
    [offered] = document_options(data, "품질 이슈 상세 건")
    assert "품질 이슈 건" in offered.label and "공급사 평가 기준.pdf" in offered.label
    assert offered.meaning.startswith("자료 기준(미승인)")
    assert "rejected_qty(불합격 수량) > 0.05 * order_qty(발주 수량)" in offered.meaning
    assert {r.column for r in offered.refers} == {"order_qty", "rejected_qty"}
    assert document_options(data, "배송 지연 주문") == []

    asking = Clarification(
        term="품질 이슈 상세 건",
        question="어떤 기준으로 볼까요?",
        options=[Option(label=f"기준 {i}") for i in range(4)],
    )
    result = Answer(question="품질 이슈 상세 건은?", status="answered", knowledge_version=1)
    asked, _ = _asked_back(result, data, asking)
    labels = [o.label for o in asked.clarification.options]
    assert labels[0] == offered.label and labels[1:] == [f"기준 {i}" for i in range(4)]
    # A question back that offers the documents' definitions already adds none.
    held = asking.model_copy(update={"options": [offered.model_copy(update={"label": "x"})]})
    again, _ = _asked_back(result, data, held)
    assert [o.label for o in again.clarification.options] == ["x"]
    # Told by whose words an option is in, never by what it says of a document.
    named = asking.model_copy(
        update={"options": [Option(label="기준", meaning="문서 '회의록.md'의 메모를 옮긴 기준")]}
    )
    both, _ = _asked_back(result, data, named)
    assert [o.label for o in both.clarification.options] == [offered.label, "기준"]


def test_a_count_of_the_rows_and_a_distinct_count_of_the_one_column_key_are_one_definition():
    """2026-12-01: "대여 건수는 대여 기록의 수" was held different from count_distinct(rental_id),
    rental_id the rental table's key, and every question saying 대여 건수 was asked back."""
    keyed = known().model_copy(
        update={
            "tables": [
                t.model_copy(update={"key_columns": ["po_id"]}) if t.id == "shop.po_header" else t
                for t in known().tables
            ]
        }
    )
    orders = metric("shop.po_header", "orders", "발주 건수", "count_distinct", "po_id")
    rows = StructuredDefinition(mapped=True, table="shop.po_header", aggregation="count")
    assert compare(rows, orders, keyed).outcome == "equivalent"
    of_key = rows.model_copy(update={"column": "po_id"})
    assert compare(of_key, orders, keyed).outcome == "equivalent"
    # Not a key: the vendors of the orders are fewer than the orders.
    vendors = metric("shop.po_header", "vendors", "발주 공급사 수", "count_distinct", "vendor_id")
    assert compare(rows, vendors, keyed).outcome == "different"
    # Without the table's key known, nothing is assumed.
    assert compare(rows, orders, known()).outcome == "different"
    # A condition the metric lacks is still a different definition.
    held = rows.model_copy(update={"conditions": [cond("shop.po_header", "status", "4")]})
    assert compare(held, orders, keyed).outcome == "different"


def test_a_word_two_documents_define_otherwise_is_read_with_neither():
    """2026-12-01: "Failed" was defined by two services' pages otherwise (a snapshot not
    made; a profile not pushed); the first listed was taken as the question's term, and a
    question to be asked which service was answered with one of them."""
    from core.knowledge.definition_structure import ColumnComparison
    from core.query.definition_choice import document_terms

    first = quality_held()
    other = first.model_copy(
        update={
            "document_id": "doc2",
            "document_name": "다른 기준.pdf",
            "meaning": "입고 시 불합격 수량이 발주 수량의 10%를 넘는 구매오더 품목",
            "structure": StructuredDefinition(
                mapped=True,
                table="shop.po_line",
                aggregation="count",
                comparisons=[
                    ColumnComparison(
                        table="shop.po_line", column="rejected_qty", op=">", factor=0.1,
                        other="order_qty",
                    )
                ],
            ).model_dump(mode="json"),
        }
    )  # fmt: skip
    question = "품질 이슈가 있는 구매 상세 건은?"
    for order in ([first, other], [other, first]):
        data = with_held(snapshot([QUALITY]), *order)
        assert document_terms(data, question) == []
    # The same definition said in two documents is one: it is read.
    again = first.model_copy(update={"document_id": "doc3", "meaning": "같은 기준, 다른 말"})
    [term] = document_terms(with_held(snapshot([QUALITY]), first, again), question)
    assert term.term == "품질 이슈 건"


def test_a_code_list_naming_another_column_is_a_second_meaning_of_the_word():
    """2026-12-01: "Failed" was a device's state counted (one service's pages) and a
    diagnostic log's state labelled (another's code list); the code list was not counted
    as a meaning, and the device's was taken as the question's term."""
    from core.knowledge.definition_structure import CodeLabel
    from core.query.definition_choice import document_terms

    def held_as(document: str, structure: StructuredDefinition) -> DocumentDefinition:
        return DocumentDefinition(
            word="보류",
            meaning="보류 상태",
            document_id=document,
            document_name=f"{document}.md",
            usable=True,
            structure=structure.model_dump(mode="json"),
        )

    counted = held_as(
        "lines",
        StructuredDefinition(
            mapped=True,
            table="shop.po_line",
            aggregation="count",
            conditions=[cond("shop.po_line", "status", "HOLD")],
        ),
    )

    def labelled(table_id: str, value: str = "HOLD") -> DocumentDefinition:
        label = CodeLabel(table=table_id, column="status", value=value, label="보류")
        return held_as("codes", StructuredDefinition(mapped=True, code_labels=[label]))

    question = "보류 상태인 구매 상세는 몇 건이야?"
    data = snapshot([QUALITY])
    assert document_terms(with_held(data, counted, labelled("shop.po_header")), question) == []
    # The same code labelled ("hold" as the catalog writes it otherwise) is the same meaning.
    [term] = document_terms(with_held(data, counted, labelled("shop.po_line", "hold")), question)
    assert term.term == "보류"


def test_one_definition_counted_either_way_is_one_meaning():
    """2026-12-01: 주요 장르 was written by one document as a count of the genre rows and by
    another as a distinct count of the genre key; read as two definitions, the word was
    read with neither, and the question asked back what the documents had said."""
    from core.query.definition_choice import document_terms

    genres = table(
        "shop.genre",
        [column("genre_id", "string", "identifier"), column("name", "string", "attribute")],
        key_columns=["genre_id"],
        key_verified=True,
    )
    kept = [cond("shop.genre", "name", ["Action", "Drama"], op="in")]

    def held_as(document: str, **counted) -> DocumentDefinition:
        return DocumentDefinition(
            word="주요 장르",
            meaning="주요 장르는 Action, Drama이다.",
            document_id=document,
            document_name=f"{document}.docx",
            usable=True,
            structure=StructuredDefinition(
                mapped=True, table="shop.genre", conditions=kept, **counted
            ).model_dump(mode="json"),
        )

    rows = held_as("rows", aggregation="count")
    keys = held_as("keys", aggregation="count_distinct", column="genre_id")
    question = "주요 장르 대여 건수는?"
    [term] = document_terms(with_held(snapshot([genres]), rows, keys), question)
    assert term.term == "주요 장르"
    # A distinct count of another column counts something else: two meanings, neither read.
    names = held_as("names", aggregation="count_distinct", column="name")
    assert document_terms(with_held(snapshot([genres]), rows, names), question) == []


def _stay(
    document: str = "desk", segment: int = 3, meaning: str = "", **read
) -> DocumentDefinition:
    """What a document says of a late stay, and the structure it was read as."""
    return DocumentDefinition(
        word="늦은 숙박",
        meaning=meaning or "늦은 숙박은 정오가 지나 나간 숙박이다.",
        document_id=document,
        document_name=f"{document}.md",
        citations=[f"document:{document}#analysis-1/segment-{segment}"],
        usable=True,
        structure=StructuredDefinition(mapped=True, table="inn.stay", **read).model_dump(
            mode="json"
        ),
    )


STAYS = table(
    "inn.stay",
    [
        column("stay_id", "string", "identifier"),
        column("booking_no", "string", "identifier"),
        column("out_cd", "string", "code", values=["L", "N"]),
        column("view", "string", "code", label="전망", values=["Garden", "Sea"]),
    ],
)
LATE = [cond("inn.stay", "out_cd", "L")]
HOW_MANY = "늦은 숙박은 몇 건이야?"


def test_what_a_reading_names_beside_what_it_counts_tells_no_two_meanings_apart():
    """2026-12-24: a class said once as a definition and once as a rule that puts its rows in
    it, and a definition whose sentence names the column's codes too, were each read as two,
    and the word with neither."""
    from core.knowledge.definition_structure import CodeLabel
    from core.query.definition_choice import document_terms

    said = _stay(aggregation="count", conditions=LATE)
    rule = _stay(
        meaning="정오 뒤에 나가면 늦은 숙박으로 적는다.",
        aggregation="count",
        conditions=LATE,
        assigns="늦은 숙박",
    )
    labels = [
        CodeLabel(table="inn.stay", column="out_cd", value=v, label=m)
        for v, m in (("L", "늦음"), ("N", "제때"))
    ]
    named = _stay(aggregation="count", conditions=LATE, code_labels=labels)
    for other in (rule, named):
        [term] = document_terms(with_held(snapshot([STAYS]), said, other), HOW_MANY)
        assert "out_cd = L" in term.meaning and "count(*)" in term.meaning
    # Nor two options of a question back, where they conflict with one metric.
    counts = MetricKnowledge(
        id="late",
        name="late",
        label="늦은 숙박 수",
        table="inn.stay",
        aggregation="count",
        target_column=None,
        time_column=None,
    )
    data = snapshot([STAYS], metrics=[counts])
    each = [d.model_copy(update={"usable": False, "metrics": ["late"]}) for d in (said, named)]
    asking = definition_choice(with_held(data, *each), counted("late"), HOW_MANY)
    assert asking is not None and len(asking.options) == 2


def test_what_one_passage_says_of_a_word_in_two_structures_is_given_in_its_words():
    """2026-12-24: one sentence said what a late stay is, the next that the rooms of one
    booking count once; each read as a structure, the question was given neither."""
    from core.query.definition_choice import document_terms, used_definition_notes

    said = _stay(aggregation="count", conditions=LATE)
    once = {"aggregation": "count_distinct", "column": "booking_no", "conditions": LATE}
    how = "한 예약의 방이 여럿이면 늦은 숙박 한 건으로 센다."
    data = with_held(snapshot([STAYS]), said, _stay(meaning=how, **once))
    [term] = document_terms(data, HOW_MANY)
    assert said.meaning in term.meaning and how in term.meaning
    assert "카탈로그로" not in term.meaning  # neither structure is chosen
    assert [n.code for n in used_definition_notes(data, HOW_MANY)] == [
        "figure.document_definition_used"
    ]
    # Another passage, or another document (its words the same too), means another thing.
    for other in (_stay(segment=9, meaning=how, **once), _stay("tour", **once)):
        assert document_terms(with_held(snapshot([STAYS]), said, other), HOW_MANY) == []


def test_a_rule_that_puts_more_rows_in_a_words_class_is_said_with_its_definition():
    """Wherever its document says it: a stay of no code is a late one too."""
    from core.query.definition_choice import document_terms

    said = _stay(aggregation="count", conditions=LATE)
    none = _stay(
        segment=8,
        meaning="나간 시각이 비어 있으면 늦은 숙박으로 본다.",
        aggregation="count",
        conditions=[cond("inn.stay", "out_cd", "", op="is null")],
        assigns="늦은 숙박",
    )
    [term] = document_terms(with_held(snapshot([STAYS]), none, said), HOW_MANY)
    # In the document's order, whichever is held first.
    assert f"{said.meaning} {none.meaning}" in term.meaning


def _in_words(d: DocumentDefinition) -> DocumentDefinition:
    """A definition not read whole: its document's words, what was read of them beside."""
    part = {**d.structure, "mapped": False, "unmapped": ["정오"]}
    update = {"structure": None, "partial": part, "usable": False, "read_as_words": True}
    return d.model_copy(update=update)


def _terms(*held: DocumentDefinition) -> list:
    """What a question saying the word is given of the definitions held (for_questions)."""
    from core.query.definition_choice import document_terms

    known = snapshot([STAYS])
    return document_terms(with_held(known, *for_questions(known, held)), HOW_MANY)


# What another document says is charged for the word, put to a class of its own.
CHARGED = _stay(
    "handbook",
    meaning="늦은 숙박은 반나절 요금을 더 받는다. 문이 닫혀 있던 날은 뺀다.",
    aggregation="count",
    conditions=[cond("inn.stay", "view", "Sea")],
    assigns="추가 요금을 내는 숙박",
)


@pytest.mark.parametrize("rule", [CHARGED, _in_words(CHARGED)], ids=["whole", "in_part"])
@pytest.mark.parametrize("whole", [True, False], ids=["read_whole", "in_words"])
def test_what_another_documents_rule_says_of_a_word_is_no_second_meaning_of_it(rule, whole):
    """2026-12-24: beside a glossary that defines the word, a rule of that name in the
    handbook hid it: the question was given neither, or what is charged alone."""
    said = _stay(aggregation="count", conditions=LATE)
    said = said if whole else _in_words(said)
    for held in ((said, rule), (rule, said)):
        [term] = _terms(*held)
        assert term.source == "document:desk" and said.meaning in term.meaning
        assert rule.meaning not in term.meaning
        assert ("out_cd = L" in term.meaning) is whole


@pytest.mark.parametrize("document", ["desk", "tour"])
def test_what_is_said_of_a_word_beside_its_structure_is_said_after_it(document):
    """2026-12-24: a word its document reads onto a column in one sentence, and says more of in
    another, was given as the second alone: a question keeps one term of a name."""
    said = _stay(aggregation="count", conditions=LATE)
    more = _stay(document, 5, "전망이 좋은 방의 늦은 숙박은 따로 적는다.", aggregation="count")
    more = _in_words(more).model_copy(update={"named": [("inn.stay", "view")]})
    for held in ((said, more), (more, said)):
        [term] = _terms(*held)
        assert term.source == "document:desk"
        first, _, after = term.meaning.partition("[카탈로그로: ")
        assert said.meaning in first and "out_cd = L" in after
        assert more.meaning in after and f"'{document}.md'" in after
        assert [(r.table, r.column) for r in term.refers] == [
            ("inn.stay", "out_cd"),
            ("inn.stay", "view"),
        ]


def test_a_rule_is_what_a_word_means_where_no_document_defines_it():
    [term] = _terms(CHARGED)
    assert CHARGED.meaning in term.meaning and "view = Sea" in term.meaning


def test_a_rule_read_in_part_is_said_with_the_definition_of_its_own_document():
    """What it left out is taken off before a question is read, its mark is not."""
    said = _in_words(_stay(aggregation="count", conditions=LATE))
    none = _in_words(
        _stay(
            segment=8,
            meaning="나간 시각이 비어 있으면 늦은 숙박으로 본다.",
            aggregation="count",
            assigns="늦은 숙박",
        )
    )
    [term] = _terms(none, said)
    assert f"{said.meaning} {none.meaning}" in term.meaning
    # Two definitions of two passages still mean two things.
    other = none.model_copy(update={"partial": {**none.partial, "assigns": ""}})
    assert _terms(other, said) == []


@pytest.mark.parametrize(
    ("defined", "said", "alike"),
    [
        ("No-show", "no-show", True),
        ("No-show (NS)", "No-show", True),
        ("No-show", "No-show (NS)", True),
        ("No-show", "No shows", True),
        ("노쇼 예약", "노쇼예약 건수", True),
        ("当日取消", "当日取消", True),
        # A shorter or a longer name, and another word of the same short form, are others.
        ("No-show", "No-show fee", False),
        ("No-show (NS)", "Net sales (NS)", False),
        ("当日取消", "当日取消料", False),
    ],
)
def test_who_defines_a_word_is_told_by_its_forms_and_endings(defined, said, alike):
    by = defined_by([(defined, "guide"), ("Another", "other")], canonical(snapshot([STAYS])))
    assert by(said) == ({"guide"} if alike else set())
    assert by("") == set()


def test_a_list_that_calls_its_codes_by_themselves_says_which_column_the_word_is():
    """Beside their column such names say nothing, and the question was not told what the
    document calls it. One that names them otherwise is shown there, and is no term."""
    from core.knowledge.definition_structure import CodeLabel
    from core.query.definition_choice import document_terms, read_as_term

    def listing(**names: str) -> DocumentDefinition:
        labels = [
            CodeLabel(table="inn.stay", column="view", value=v, label=m) for v, m in names.items()
        ]
        return _stay(code_labels=labels).model_copy(update={"word": "바라보는 쪽"})

    question = "바라보는 쪽마다 숙박 건수는?"
    plain, naming = listing(Sea="sea", Garden="Garden"), listing(Sea="바다", Garden="정원")
    [term] = document_terms(with_held(snapshot([STAYS]), plain), question)
    assert "이 말은 수치가 아니라 컬럼 view(전망)의 값" in term.meaning
    assert [(r.table, r.column) for r in term.refers] == [("inn.stay", "view")]
    assert document_terms(with_held(snapshot([STAYS]), naming), question) == []
    assert read_as_term(plain) and not read_as_term(naming)
    # Two columns are two meanings of the word.
    other = plain.model_copy(deep=True)
    for label in other.structure["code_labels"]:
        label["column"] = "out_cd"
    assert document_terms(with_held(snapshot([STAYS]), plain, other), question) == []


def test_a_code_list_finds_the_table_by_its_values_whatever_the_words() -> None:
    """A handbook's "evening state" is a daily column the catalog calls by a code: the column
    holding nothing outside the list finds its table. One holding a value outside it, one of a
    single value and a list of one find nothing."""
    day = table("fleet.day", [column("st", "string", "code", values=["R", "w", "T"])])
    few = table("fleet.few", [column("st", "string", "code", values=["R", "W"])])
    other = table("fleet.other", [column("st", "string", "code", values=["R", "X"])])
    single = table("fleet.single", [column("st", "string", "code", values=["R"])])
    known = snapshot([few, day, other, single])
    assert tables_holding(known, ["R", "W", "T", "S"]) == ["fleet.day", "fleet.few"]
    assert tables_holding(known, ["R", " "]) == [] and tables_holding(known, []) == []
