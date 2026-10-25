"""A measure naming a metric id the knowledge does not hold (a model's mistyped id): the
metric its label names, or the one whose id it begins as, read; never refused as a
figure of no time before the definition ask (2026-10-24 purchasing: "2025년 7월 공급사별
구매 금액 상위 5곳은?" refused, "총 결제 금액 합계에는 기간을 읽을 시간이 없습니다").
Synthetic tables only."""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import column, join, snapshot, table

from core.analysis.athena import QueryResult
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import Concept, KnowledgeSnapshot, MetricKnowledge
from core.query.answer import answer
from core.query.definition_choice import definition_choice
from core.query.settle import by_sense, settle
from core.query.spec import Measure, Period, QuerySpec

HEADER = table(
    "shop.po_header",
    [
        column("po_id", "string", "identifier"),
        column("vendor_id", "string", "identifier"),
        column("total_due", "double", "measure", label="총액"),
        column("order_date", "date", "time"),
    ],
    grain_columns=["po_id"],
)
DETAIL = table(
    "shop.po_detail",
    [column("po_id", "string", "identifier"), column("line_total", "double", "measure")],
)
VENDOR = table(
    "shop.vendor", [column("vendor_id", "string", "identifier")], role="dimension", label="공급업체"
)
TOTAL_DUE = MetricKnowledge(
    id="shop.po_header.total_due",
    name="total_due",
    label="총 결제 금액",
    table="shop.po_header",
    aggregation="sum",
    target_column="total_due",
    time_column=None,
)


def known(*metrics: MetricKnowledge) -> KnowledgeSnapshot:
    found = snapshot(
        [VENDOR, HEADER, DETAIL],
        joins=[
            join("shop.po_header", "shop.vendor", ("vendor_id", "vendor_id")),
            join("shop.po_detail", "shop.po_header", ("po_id", "po_id")),
        ],
        metrics=list(metrics),
    )
    vendor = Concept(
        name="vendor", label="공급업체", synonyms=["공급사"], identifiers=["shop.vendor.vendor_id"]
    )
    return found.model_copy(update={"concepts": [vendor]})


def held(**update) -> DocumentDefinition:
    return DocumentDefinition(
        document_id="doc", document_name="구매 승인 정책.pdf", structure=None, **update
    )


def with_held(data: KnowledgeSnapshot, *definitions: DocumentDefinition) -> KnowledgeSnapshot:
    data._document_definitions = list(definitions)
    return data


PO = TOTAL_DUE.model_copy(
    update={"id": "metric_1c24d646300d43b2b11c198e8b35213f", "time_column": "order_date"}
)
# Another table's figure of the same name, of no time.
LINES = TOTAL_DUE.model_copy(
    update={
        "id": "metric_f127ae145acd45d6a6b9ed3aaf30ce4a",
        "table": "shop.po_detail",
        "target_column": "line_total",
    }
)
MISTYPED = "metric_1c24d640d1b5f4bcd0f91b817d1"
JULY = Period(start=date(2025, 7, 1), end=date(2025, 7, 31), quote="2025년 7월")
QUESTION = "2025년 7월 공급사별 구매 금액 상위 5곳은?"


def written(metric_id, label="총 결제 금액", by_vendor=True):
    from core.query.spec import Dimension

    return QuerySpec(
        answerable=True,
        measures=[Measure(metric=metric_id, label=label)],
        dimensions=[Dimension(table="shop.vendor", column="vendor_id", label="공급사")]
        if by_vendor
        else [],
        time_sense="period",
        period=JULY,
    )


def test_a_mistyped_id_reads_the_metric_only_its_label_its_id_and_the_spec_all_name():
    data = known(PO, LINES)
    # Its label names two; its id begins as one's; the spec reads that one's vendor.
    assert settle(data, written(MISTYPED)).measures[0].metric == PO.id
    # Never guessed (review d035bb96e No 3): the label alone with no id alike, the id
    # alike with no label naming it, or no other part of the spec read beside it.
    for unrepaired in (
        written("metric_0000"),
        written(MISTYPED, label="소계"),
        written(MISTYPED, by_vendor=False),
        written("shop.po_header.subtotal"),
    ):
        assert settle(data, unrepaired).measures[0].metric == unrepaired.measures[0].metric
    # Unrepaired, no refusal for a sense of time: the plan names the unknown metric,
    # which a repair reads again.
    unnamed = written("metric_0000", label="다른 것")
    assert not by_sense(data, unnamed).refused


def test_the_definition_ask_comes_through_with_the_figures_that_read_the_period():
    amount = held(word="구매 금액", meaning="세금·운임을 뺀 소계", metrics=[PO.id, LINES.id])
    data = with_held(known(PO, LINES), amount)
    got = answer(
        QUESTION, data, client=FakeModel(written(MISTYPED).model_dump(mode="json")),
        model_id="m", run_sql=lambda *a: QueryResult(["m0"], [["1"]], 0),
        today=date(2026, 10, 24),
    )  # fmt: skip
    assert got.status == "needs_clarification", got.message
    # Both computed, a period asked: the figure of no time is no option.
    both = written(PO.id).model_copy(
        update={"measures": [Measure(metric=PO.id, label="a"), Measure(metric=LINES.id, label="b")]}
    )
    asking = definition_choice(data, both, QUESTION)
    assert asking is not None
    assert [o.label.split(" (")[0] for o in asking.options] == ["문서의 정의", "총 결제 금액"]
    assert all("po_detail" not in o.label for o in asking.options)
    assert HEADER.id == PO.table
