"""A purchasing project: Korean documents over a
warehouse whose columns are English, each definition read onto the catalog (given here
as the model would read it) and compared by structure, measured where two may agree.

- 활성 공급사: the flag and a purchase order in the last six months; the metric, the flag
  alone. Different: asked.
- 우선 공급사: the same flag in words. Equivalent: answered.
- 구매금액: the header's subtotal. The lines' sum is the same on the data (measured equal),
  the total due is not: asked between the subtotal and the total due only.
- 구매오더 금액: the total due. The data's total-due metric is it; the lines' sum is not.
  A question computing the total due is answered.
Synthetic tables and wording."""

from dataclasses import replace
from datetime import UTC, datetime

from application.artifacts import InMemoryArtifactStore
from application.knowledge.document_definitions import (
    CONTEXT,
    MOST_DEFINITIONS,
    Comparer,
    pending,
)
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from core.analysis.athena import QueryResult
from core.analysis.interpret import Filter
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentEntity,
    DocumentStatement,
    Evidence,
)
from core.knowledge.definition_structure import (
    ColumnComparison,
    DefinedCondition,
    RelatedRows,
    StructuredDefinition,
)
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.query.definition_choice import definition_choice
from core.query.spec import Condition, Measure, QuerySpec

NOW = datetime(2026, 10, 21, tzinfo=UTC)
VENDOR, HEADER, DETAIL = "purchasing.vendor", "purchasing.po_header", "purchasing.po_detail"


def metric(table, name, label, synonyms, aggregation, column, filters=()):
    return MetricKnowledge(
        id=f"{table}.{name}",
        name=name,
        label=label,
        synonyms=synonyms,
        table=table,
        aggregation=aggregation,
        target_column=column,
        filters=list(filters),
        time_column=None,
    )


def flag(column):
    return [Filter(column=column, op="=", value="true")]


ACTIVE = metric(
    VENDOR, "active", "활성 공급업체 수", ["거래 중인 공급사 수"], "count_distinct",
    "business_entity_id", flag("active_flag"),
)  # fmt: skip
PREFERRED = metric(
    VENDOR, "preferred", "우선 공급업체 수", [], "count_distinct", "business_entity_id",
    flag("preferred_vendor_status"),
)  # fmt: skip
LINES = metric(
    DETAIL, "lines", "총 구매 금액", ["구매 금액 합계", "발주 금액"], "sum", "line_total"
)
TOTAL = metric(HEADER, "total", "총 결제 금액 합계", ["총 발주 금액"], "sum", "total_due")
SUBTOTAL = metric(
    HEADER, "subtotal", "소계 합계", ["세전 구매액", "상품 금액 합계"], "sum", "sub_total"
)
# Other columns of the header, summed the same way: no reading of "구매 금액".
TAX = metric(HEADER, "tax", "세금 합계", ["세액 합계"], "sum", "tax_amt")
FREIGHT = metric(HEADER, "freight", "운임 합계", ["배송비 합계"], "sum", "freight")


# The values the catalog lists (as the profile reads them).
VALUES = {
    "active_flag": ["true", "false"],
    "preferred_vendor_status": ["true", "false"],
    "status": ["1", "2", "3", "4"],
}


def knowledge() -> KnowledgeSnapshot:
    def table(id_, label, *columns):
        database, name = id_.split(".")
        return TableKnowledge(
            id=id_, database=database, name=name, label=label, source_id="s", rows=4012,
            partition_bytes=50_000,
            columns=[
                ColumnKnowledge(
                    name=c,
                    type="double" if c.endswith(("total", "due", "amt", "freight")) else "string",
                    values=VALUES.get(c, []),
                )
                for c in columns
            ],
        )  # fmt: skip

    def join(child, parent, pair):
        return JoinKnowledge(
            id=f"{child}->{parent}", child_table=child, parent_table=parent, pairs=[pair],
            cardinality="N:1", inner_safe=True,
        )  # fmt: skip

    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[
            table(
                VENDOR, "공급업체", "business_entity_id", "active_flag", "preferred_vendor_status"
            ),
            table(
                HEADER,
                "구매 주문 헤더",
                "purchase_order_id",
                "vendor_id",
                "status",
                "sub_total",
                "total_due",
                "tax_amt",
                "freight",
                "order_date",
            ),
            table(
                DETAIL,
                "구매 주문 상세",
                "purchase_order_id",
                "line_total",
                "order_qty",
                "rejected_qty",
            ),
        ],
        joins=[
            join(HEADER, VENDOR, ("vendor_id", "business_entity_id")),
            join(DETAIL, HEADER, ("purchase_order_id", "purchase_order_id")),
        ],
        code_domains=[],
        concepts=[
            Concept(
                name="vendor",
                label="공급업체",
                synonyms=["공급사", "벤더", "거래처"],
                identifiers=[f"{VENDOR}.business_entity_id"],
            ),
            Concept(name="customer", label="고객", synonyms=["거래처", "구매자"]),
            Concept(
                name="purchase_order",
                label="구매 주문",
                synonyms=["구매 오더", "발주", "PO"],
                identifiers=[f"{HEADER}.purchase_order_id"],
            ),
        ],
        metrics=[ACTIVE, PREFERRED, LINES, TOTAL, SUBTOTAL, TAX, FREIGHT],
    )


ACTIVE_TEXT = (
    "활성 공급사는 공급사 마스터에 사용 상태(Active)로 등록되어 있고 최근 6개월 이내에 "
    "발행된 구매오더가 1건 이상 있는, 두 조건을 모두 만족하는 공급사이다."
)
PREFERRED_TEXT = "우선 공급사(Preferred Vendor)는 구매 시스템에서 우선 공급사 표시가 된 공급사이다."
AMOUNT_TEXT = "구매 실적 보고의 구매금액은 세금과 운임을 뺀 소계(Subtotal) 기준으로 집계한다."
AMOUNT_AGAIN = AMOUNT_TEXT.replace("집계한다", "집계합니다")
QUALITY_TEXT = (
    "입고 시 불합격 수량(Rejected Quantity)이 발주 수량의 5%를 넘는 구매오더 품목은 품질 이슈 "
    "건으로 분류한다."
)
ORDER_TEXT = "승인 기준 구매오더 금액은 총액(Total Due)으로, 품목 소계에 세금과 운임을 더한다."

VENDORS = {
    "mapped": True,
    "table": VENDOR,
    "aggregation": "count_distinct",
    "column": "business_entity_id",
}
STRUCTURES = {
    ACTIVE_TEXT: StructuredDefinition(
        **VENDORS,
        conditions=[DefinedCondition(table=VENDOR, column="active_flag", op="=", value="true")],
        related_rows=[RelatedRows(table=HEADER, within_days=183, time_column="order_date")],
    ),
    PREFERRED_TEXT: StructuredDefinition(
        **VENDORS,
        conditions=[
            DefinedCondition(table=VENDOR, column="preferred_vendor_status", op="=", value="TRUE")
        ],
    ),
    AMOUNT_TEXT: StructuredDefinition(
        mapped=True, table=HEADER, aggregation="sum", column="sub_total"
    ),
    AMOUNT_AGAIN: StructuredDefinition(
        mapped=True, table=HEADER, aggregation="sum", column="sub_total"
    ),
    QUALITY_TEXT: StructuredDefinition(
        mapped=True,
        table=DETAIL,
        aggregation="count",
        comparisons=[
            ColumnComparison(
                table=DETAIL, column="rejected_qty", op=">", factor=0.05, other="order_qty"
            )
        ],
    ),
    ORDER_TEXT: StructuredDefinition(
        mapped=True, table=HEADER, aggregation="sum", column="total_due"
    ),
}


def on_the_data(_source: str, sql: str, _cap: int) -> QueryResult:
    """Every order's subtotal is its lines' sum; its total due is about 10% more."""
    figure = {
        "sub_total": 1000.0,
        "line_total": 1000.0,
        "total_due": 1100.0,
        "tax_amt": 80.0,
        "freight": 20.0,
    }
    found = [figure[c] for c in sorted((c for c in figure if c in sql), key=sql.find)]
    return QueryResult(["m0", "m1"], [[str(v) for v in found[:2]]], 0)


COMPARER = Comparer(
    structure=lambda _snapshot, _tables, _word, meaning: STRUCTURES.get(meaning),
    measure=on_the_data,
)


def read(id_, *said):
    entity = DocumentEntity(
        id="e1", name="문서", concept="document",
        mentions=[Evidence(segment=0, quote=said[0][1][:10], start=0, end=10)],
    )  # fmt: skip
    return DocumentAnalysis(
        project_id="p", document_id=id_, version=1, created_at=NOW, model="m",
        prompt_version="1", entities=[entity],
        statements=[
            DocumentStatement(
                id=f"s{i}", kind="definition", term=term, text=text, entities=["e1"],
                evidence=Evidence(segment=i, quote=text, start=0, end=len(text)),
            )
            for i, (term, text) in enumerate(said)
        ],
    )  # fmt: skip


def document(id_, name):
    return Document(
        id=id_, project_id="p", name=name, media_type="application/pdf", uploaded_by="u",
        uploaded_at=NOW, status="analyzed", analysis_version=1, sha256=id_ * 4,
    )  # fmt: skip


def registered():
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, versions, knowledge(), origin="t", applied="automatic", replaces=None
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    intake = ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), versions)
    intake.document(
        document("policy", "01-purchasing-approval-policy.pdf"),
        read(
            "policy",
            ("구매금액", AMOUNT_TEXT),
            ("구매오더 금액", ORDER_TEXT),
            # The same definition said again in other words: one alternative.
            ("구매금액", AMOUNT_AGAIN),
        ),
        comparer=COMPARER,
    )
    intake.document(
        document("rating", "02-vendor-rating-standard.pdf"),
        read(
            "rating",
            ("활성 공급사", ACTIVE_TEXT),
            ("우선 공급사", PREFERRED_TEXT),
            ("품질 이슈 건", QUALITY_TEXT),
        ),
        comparer=COMPARER,
    )
    return registry


def test_cards_are_made_only_where_the_answers_differ():
    registry = registered()
    cards = {
        row.data["definition"]["word"]: row.data["definition"]["alternatives"]
        for row in registry.records.page("p", CONTEXT)[0]
        if "definition" in row.data
    }
    assert sorted(cards) == ["구매금액", "구매오더 금액", "활성 공급사"]
    [active] = cards["활성 공급사"]
    assert active["metrics"] == [ACTIVE.id]
    [amount] = cards["구매금액"]
    assert amount["citations"] == [
        "document:policy#analysis-1/segment-0",
        "document:policy#analysis-1/segment-2",
    ]
    # The lines' sum measured equal to the subtotal; the total due measured apart.
    assert amount["metrics"] == [TOTAL.id]
    assert sorted(amount["equivalent"]) == sorted([LINES.id, SUBTOTAL.id])
    assert "1,000.00" in amount["reasons"][LINES.id]
    # Tax and freight sums share the table and function, not the word: not compared.
    assert {TAX.id, FREIGHT.id}.isdisjoint(amount["reasons"])
    [order] = cards["구매오더 금액"]
    assert sorted(order["metrics"]) == sorted([LINES.id, SUBTOTAL.id])
    assert order["equivalent"] == [TOTAL.id]
    # 우선 공급사 is the metric's own definition: no card, nothing pending.
    assert "우선 공급사" not in {d.word for d in pending(registry.records, "p")}


def spec(*measures, filters=()):
    return QuerySpec(answerable=True, measures=list(measures), filters=list(filters))


def test_acceptance_questions_ask_only_where_a_definition_changes_the_answer():
    data = knowledge()
    data._document_definitions = pending(registered().records, "p")

    def asked(text, query):
        return definition_choice(data, query, text)

    vendors = asked("활성 공급사는 몇 곳?", spec(Measure(metric=ACTIVE.id, label="n")))
    assert vendors is not None
    assert [o.label.split(" (")[0] for o in vendors.options] == ["문서의 정의", "활성 공급업체 수"]

    question = "2025년 7월 공급사별 구매 금액 상위 5곳"
    top = asked(question, spec(Measure(metric=TOTAL.id, label="v")))
    assert top is not None
    # 소계 against 총액 only: the lines' sum is the subtotal, said with the document's.
    assert [o.label.split(" (")[0] for o in top.options] == ["문서의 정의", "총 결제 금액 합계"]
    assert "총 구매 금액" in top.options[0].description
    assert asked(question, spec(Measure(metric=LINES.id, label="v"))) is None

    waiting = spec(
        Measure(table=HEADER, column="purchase_order_id", aggregation="count", label="n"),
        filters=[
            Condition(table=HEADER, column="total_due", op=">=", value="50000"),
            Condition(table=HEADER, column="status", op="=", value="1"),
        ],
    )
    assert asked("구매오더 금액이 5만 달러 이상인 대기 건", waiting) is None
    assert asked("우선 공급사는 몇 곳?", spec(Measure(metric=PREFERRED.id, label="n"))) is None


def test_a_measuring_query_past_its_cap_or_of_no_known_bound_is_not_run():
    from dataclasses import replace

    ran: list[str] = []

    def counted(source, sql, cap):
        ran.append(sql)
        return on_the_data(source, sql, cap)

    def amount_card(comparer, data):
        artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
        publish_version(artifacts, versions, data, origin="t", applied="automatic", replaces=None)
        registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
        ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), versions).document(
            document("policy", "01.pdf"),
            read("policy", ("구매금액", AMOUNT_TEXT)),
            comparer=comparer,
        )
        return {d.word: d for d in pending(registry.records, "p")}["구매금액"]

    tight = replace(COMPARER, measure=counted, scan_limit_bytes=10_000)
    held = amount_card(tight, knowledge())
    assert ran == [] and held.metrics == [] and LINES.id in held.pending
    assert "한도를 넘음" in held.reasons[LINES.id]
    unsized = knowledge()
    for t in unsized.tables:
        t.partition_bytes = None
    held = amount_card(replace(COMPARER, measure=counted), unsized)
    assert ran == [] and "미리 알 수 없음" in held.reasons[LINES.id]
    # Within the cap, run with it.
    assert amount_card(replace(COMPARER, measure=counted), knowledge()).metrics == [TOTAL.id]
    assert ran


def test_a_rule_no_metric_holds_is_the_documents_definition_a_question_is_read_with():
    from application.questions.conversation_state import with_document_terms
    from core.query.definition_choice import compares_columns

    registry = registered()
    held = {d.word: d for d in pending(registry.records, "p")}
    quality = held["품질 이슈 건"]
    assert quality.usable and quality.metrics == [] and quality.pending == []
    # No card: nothing in the data defines it otherwise.
    cards = [r for r in registry.records.page("p", CONTEXT)[0] if "definition" in r.data]
    assert "품질 이슈 건" not in {r.data["definition"]["word"] for r in cards}
    data = knowledge()
    data._document_definitions = list(held.values())
    read = with_document_terms(data, "품질 이슈 공급사")
    [term] = [t for t in read.terms if t.term == "품질 이슈 건"]
    assert "rejected_qty > 0.05 * order_qty" in term.meaning and "자료 기준" in term.meaning
    assert compares_columns(read, "품질 이슈 공급사")
    assert with_document_terms(data, "활성 공급사는 몇 곳?").terms == []


STATUS_TEXT = "구매오더 상태(Status)는 1=승인 대기, 2=승인, 3=반려, 4=완료로 기록한다."


def test_a_documents_code_list_is_kept_usable_and_labels_the_column_cited():
    from core.knowledge.definition_structure import CodeLabel
    from core.knowledge.document_definitions import still_held, with_document_labels

    codes = {"1": "승인 대기", "2": "승인", "3": "반려", "4": "완료"}
    # As the model reads it (taken from a real call): its table, no aggregation.
    structure = StructuredDefinition(
        mapped=True,
        table=HEADER,
        code_labels=[
            CodeLabel(table=HEADER, column="status", value=v, label=m) for v, m in codes.items()
        ],
    )
    comparer = Comparer(structure=lambda *_: structure)
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, versions, knowledge(), origin="t", applied="automatic", replaces=None
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), versions).document(
        document("policy", "01-purchasing-approval-policy.pdf"),
        read("policy", ("구매오더 상태", STATUS_TEXT)),
        comparer=comparer,
    )
    [held] = pending(registry.records, "p")
    assert held.usable and held.citations
    data = knowledge()
    data._document_definitions = still_held(data, [held])
    labelled = with_document_labels(data)
    status = next(c for c in labelled.table(HEADER).columns if c.name == "status")
    assert {v: label.meaning for v, label in status.value_labels.items()} == codes
    assert labelled._document_labels == {f"{HEADER}.status": "01-purchasing-approval-policy.pdf"}
    # A code list is no term a question is read with.
    from application.questions.conversation_state import with_document_terms

    assert with_document_terms(labelled, "구매오더 상태별 건수").terms == []


BAND_RULE = (
    "구매오더 총액이 50,000달러 이상이면 구매본부장이 승인하며, "
    "추가 절차로 재무팀 사전 검토를 거친다."
)
SCHEDULE_RULE = "구매기획팀은 장기 대기 건을 매월 첫째 주에 구매본부장에게 보고한다."


def test_a_condition_to_assignee_rule_is_the_documents_definition_of_what_it_assigns():
    """A rule of no word ("총액 5만 달러 이상이면 구매본부장이 승인") is read for the class
    it assigns by its condition: a usable definition of "구매본부장 승인", read on the
    tables the document's own definitions are on; a rule assigning nothing is no
    definition. A question saying the word is read with it."""
    from application.questions.conversation_state import with_document_terms

    seen: list[list[str]] = []

    def structure(_snapshot, tables, word, meaning):
        if word:
            return STRUCTURES.get(meaning)
        seen.append(list(tables))
        if meaning == BAND_RULE:
            return StructuredDefinition(
                mapped=True, table=HEADER, aggregation="count", assigns="구매본부장 승인",
                conditions=[
                    DefinedCondition(table=HEADER, column="total_due", op=">=", value="50000")
                ],
            )  # fmt: skip
        return StructuredDefinition(mapped=False, unmapped=[meaning])

    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, versions, knowledge(), origin="t", applied="automatic", replaces=None
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    analysis = read("policy", ("구매오더 금액", ORDER_TEXT), ("", BAND_RULE), ("", SCHEDULE_RULE))
    for s in analysis.statements[1:]:
        s.kind = "rule"
    ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), versions).document(
        document("policy", "01-purchasing-approval-policy.pdf"),
        analysis,
        comparer=replace(COMPARER, structure=structure),
    )
    held = {d.word: d for d in pending(registry.records, "p")}
    assert "" not in held and SCHEDULE_RULE not in {d.meaning for d in held.values()}
    band = held["구매본부장 승인"]
    assert band.usable and band.citations and band.meaning == BAND_RULE
    # Read on the table the document's own definition (구매오더 금액) is on, first.
    assert all(tables[0] == HEADER for tables in seen)
    data = knowledge()
    data._document_definitions = list(held.values())
    [term] = [
        t
        for t in with_document_terms(data, "구매본부장 승인 대기 건").terms
        if t.term == "구매본부장 승인"
    ]
    assert "total_due >= 50000" in term.meaning and "자료 기준" in term.meaning


def test_a_rule_registered_stays_as_its_document_is_read_again_with_a_hundred_words():
    """A policy whose next analysis defines a hundred words: the rule it registered before
    was past the limit, and its definition was taken off as one the document no longer says."""

    def structure(_snapshot, _tables, word, meaning):
        if word or meaning != BAND_RULE:
            return StructuredDefinition(mapped=False, unmapped=[meaning])
        return StructuredDefinition(
            mapped=True, table=HEADER, aggregation="count", assigns="구매본부장 승인",
            conditions=[DefinedCondition(table=HEADER, column="total_due", op=">=", value="50000")],
        )  # fmt: skip

    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, versions, knowledge(), origin="t", applied="automatic", replaces=None
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    intake = ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), versions)
    policy = document("policy", "01-purchasing-approval-policy.pdf")
    comparer = replace(COMPARER, structure=structure)
    words = [(f"항목 {i}", f"항목 {i}은 서류의 {i}번째 칸이다.") for i in range(MOST_DEFINITIONS)]
    for version, said in ((1, words[:2]), (2, words)):
        analysis = read("policy", *said, ("", BAND_RULE)).model_copy(update={"version": version})
        analysis.statements[-1].kind = "rule"
        intake.document(
            policy.model_copy(update={"analysis_version": version}), analysis, comparer=comparer
        )
        held = {d.word: d for d in pending(registry.records, "p")}
        assert held["구매본부장 승인"].usable
        assert held["구매본부장 승인"].citations[0].split("/")[0].endswith(f"analysis-{version}")


def test_two_band_rules_read_as_one_structure_are_one_alternative_cited_twice():
    """The same rule said twice ("5만 달러 이상이면 구매본부장 승인", "50,000.00달러인
    구매오더는 구매본부장 승인 대상"), read as total_due >= 50000 and >= 50000.00: one
    alternative with both citations; another number stays apart."""
    from application.knowledge.document_definitions import one_per_structure
    from core.knowledge.document_definitions import DocumentDefinition

    def band(value, segment):
        structure = StructuredDefinition(
            mapped=True, table=HEADER, aggregation="count", assigns="구매본부장 승인",
            conditions=[DefinedCondition(table=HEADER, column="total_due", op=">=", value=value)],
        )  # fmt: skip
        return DocumentDefinition(
            word="구매본부장 승인", meaning=f"총액 {value} 이상 (segment {segment})",
            document_id="policy", usable=True,
            citations=[f"document:policy#analysis-1/segment-{segment}"],
            structure=structure.model_dump(mode="json"),
        )  # fmt: skip

    [one] = one_per_structure(knowledge(), [band("50000", 1), band("50000.00", 4)])
    assert one.citations == [
        "document:policy#analysis-1/segment-1",
        "document:policy#analysis-1/segment-4",
    ]
    assert len(one_per_structure(knowledge(), [band("50000", 1), band("50001", 4)])) == 2
