"""Review 2026-10-22 findings on document definitions and the data's dates (docs/local/
review-2026-10-22: F1, F2, F7, F16, F23, F25). Synthetic."""

import importlib.util
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import column, snapshot, table

import core.query.answer as answering
from core.analysis.athena import QueryResult
from core.analysis.interpret import Filter
from core.knowledge.definition_structure import StructuredDefinition, compare
from core.knowledge.document_definitions import DocumentDefinition, still_held
from core.query.data_dates import checked
from core.query.spec import Measure, QuerySpec, RelativePeriod

# This folder's helpers by their file: the application's tests hold a module of the same
# name, and a run collecting both imports whichever comes first under it.
_spec = importlib.util.spec_from_file_location(
    "core_test_document_definitions", Path(__file__).parent / "test_document_definitions.py"
)
assert _spec is not None and _spec.loader is not None
_definitions = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_definitions)
ACTIVE, ACTIVE_DOC, LINES = _definitions.ACTIVE, _definitions.ACTIVE_DOC, _definitions.LINES
PREFERRED, PREFERRED_DOC = _definitions.PREFERRED, _definitions.PREFERRED_DOC
cond, held, known = _definitions.cond, _definitions.held, _definitions.known
metric, with_held = _definitions.metric, _definitions.with_held

MEASURED = {"2024-01-01", "2025-09-21"}


# F2: only the data's own ends are claims; the clause goes, formatting stays.
def test_dates_of_the_answer_itself_are_no_claims_of_the_datas_end():
    for kept in (
        "From 2025-07-01 through 2025-09-21, revenue was 1,234,000.",
        "Revenue from 2025-07-01 until 2025-07-31 was 1,234,000. Orders were 50.",
        "고객 A의 마지막 구매일은 2025-08-03입니다.",
        "가장 최근 주문은 2025-09-20에 들어왔고 금액은 30,000원입니다.",
        "2025-07-01부터 있었던 주문은 120건입니다.",
        "The earliest signup in the cohort was 2025-03-02, and 412 users joined.",
    ):
        assert checked(kept, MEASURED) == kept


def test_a_wrong_claim_of_the_datas_end_loses_its_clause_and_keeps_the_layout():
    md = (
        "## 요약\n- 주문 수: 120건\n- 매출: 3,000,000원\n\n| 월 | 매출 |\n|---|---|\n"
        "| 2025-08 | 1,000 |\n\n최근 6개월 주문은 0건이며, 데이터의 최신 주문일은 2025-10-21입니다."
    )
    out = checked(md, MEASURED)
    assert out.startswith("## 요약\n- 주문 수: 120건\n- 매출: 3,000,000원\n\n| 월 | 매출 |")
    assert "2025-10-21" not in out and "최근 6개월 주문은 0건" in out
    right = "데이터의 최신 주문일은 2025-09-21입니다."
    assert checked(right, MEASURED) == right
    assert "2025-10-21" not in checked("The data's latest date is 2025-10-21.", MEASURED)


# F1: no data is decided per figure.
def test_a_figure_of_a_table_holding_the_period_is_kept_beside_one_that_does_not():
    orders = table(
        "shop.orders",
        [column("order_id", "string", "identifier"), column("order_date", "date", "time")],
        newest_date="2026-10-21",
        earliest_date="2020-01-01",
    )
    visits = table(
        "shop.visits",
        [column("visit_id", "string", "identifier"), column("visit_date", "date", "time")],
        newest_date="2025-09-21",
        earliest_date="2020-01-01",
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="shop.orders", column="order_id", aggregation="count_distinct",
                    label="주문 수"),
            Measure(table="shop.visits", column="visit_id", aggregation="count_distinct",
                    label="방문 수"),
        ],
        period_relative=RelativePeriod(relative="last_n_days", n=7),
    )  # fmt: skip
    found = answering.answer(
        "최근 7일 주문 수와 방문 수", snapshot([orders, visits]),
        client=FakeModel(spec.model_dump(mode="json")), model_id="m",
        run_sql=lambda *a: QueryResult(["m0", "m1"], [["123", None]], 0),
        today=date(2026, 10, 22), check=False,
    )  # fmt: skip
    assert found.rows == [["123", None]]


# F23: the recount's period ends on the data's newest day for every kind.
def test_the_recount_clock_ends_the_period_on_the_newest_day():
    from core.query.answer import _data_clock

    for kind in ("today", "yesterday", "this_week", "this_month", "this_year"):
        r = RelativePeriod(relative=kind)
        _, end = _data_clock(r, date(2025, 9, 30), "")
        assert end == date(2025, 9, 30), kind
    _, end = _data_clock(RelativePeriod(relative="last_n_days", n=7), date(2025, 9, 21), "")
    assert end == date(2025, 9, 21)


# F7: a measurement never drops a condition.
def test_a_definition_with_a_condition_on_another_table_is_not_measured():
    from core.knowledge.definition_structure import measurable

    approved = metric("shop.po_header", "approved_sub", "승인 구매 금액", "sum", "sub_total",
                      [Filter(column="status", op="=", value="4")])  # fmt: skip
    doc = StructuredDefinition(
        mapped=True, table="shop.po_detail", aggregation="sum", column="line_total",
        conditions=[cond("shop.po_header", "status", "4")],
    )  # fmt: skip
    assert compare(doc, approved, known(approved, LINES)).outcome == "measure"
    assert not measurable(doc)


# F16: a word is matched at word boundaries (particles allowed), the longest span first.
def test_a_documents_word_is_said_only_as_a_word_of_the_question():
    from core.query.definition_choice import document_terms

    def usable(word):
        return DocumentDefinition(
            word=word, meaning=f"{word}: 승인 발주가 있는 공급사", document_id="d",
            document_name="doc.pdf", usable=True, structure=ACTIVE_DOC.model_dump(mode="json"),
        )  # fmt: skip

    for word, question in (
        ("PU", "Show the top users by order count"),
        ("PU", "input totals by vendor"),
        ("반품", "반품률이 아니라 발주 건수"),
        ("이탈", "이탈리아 공급사 발주 건수"),
    ):
        assert document_terms(with_held(known(), usable(word)), question) == [], (word, question)
    for word, question in (
        ("PU", "PU by month"),
        ("이탈", "이탈 공급사는 몇 곳?"),
        ("이탈 공급사", "이탈 공급사를 보여줘"),
    ):
        assert document_terms(with_held(known(), usable(word)), question), (word, question)


# F25: a card without its conflict is hidden; conditions are compared canonically; an
# equivalent metric edited since is compared again.
def test_a_card_whose_conflict_is_gone_is_not_shown():
    from application.knowledge.document_definitions import _context, card_view

    d = held(metrics=[ACTIVE.id], pending=[PREFERRED.id], case_id="c1", candidate_id="k1")
    context = _context(known(ACTIVE, PREFERRED), "c1", [d])
    assert card_view(known(PREFERRED), context) is None


def test_conditions_are_compared_as_they_mean():
    by = {"table": "shop.vendor", "aggregation": "count_distinct", "column": "vendor_id"}

    def m(op, value):
        return metric("shop.vendor", "x", "x", "count_distinct", "vendor_id",
                      [Filter(column="preferred", op=op, value=value)])  # fmt: skip

    for (dop, dv), (mop, mv) in (
        (("!=", "false"), ("not in", ["false"])),
        (("=", ["true"]), ("=", "true")),
        (("in", ["true"]), ("=", "true")),
        (("in", ["a", "b"]), ("in", ["b", "a"])),
        ((">=", "4"), (">=", "4.0")),
        (("=", " TRUE "), ("=", "true")),
    ):
        doc = StructuredDefinition(
            mapped=True, **by, conditions=[cond("shop.vendor", "preferred", dv, dop)]
        )
        assert compare(doc, m(mop, mv), known()).outcome == "equivalent", (dop, dv, mop, mv)


def test_an_equivalent_metric_edited_since_is_compared_again():
    d = held(
        word="우선 공급사", meaning="우선 표시 공급사", metrics=[], equivalent=[PREFERRED.id],
        structure=PREFERRED_DOC.model_dump(mode="json"),
    )  # fmt: skip
    edited = PREFERRED.model_copy(
        update={"filters": [Filter(column="preferred", op="=", value="false")]}
    )
    [now] = still_held(known(edited, ACTIVE), [d])
    assert now.metrics == [PREFERRED.id] and now.equivalent == []


def test_a_shifted_figure_holding_its_period_is_kept():
    orders = table(
        "shop.orders",
        [column("order_id", "string", "identifier"), column("order_date", "date", "time")],
        newest_date="2026-10-18",
        earliest_date="2020-01-01",
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="shop.orders", column="order_id", aggregation="count_distinct",
                    label="이번 주 주문 수"),
            Measure(table="shop.orders", column="order_id", aggregation="count_distinct",
                    label="지난 주 주문 수", period_shift="previous"),
        ],
        period_relative=RelativePeriod(relative="this_week"),
    )  # fmt: skip
    found = answering.answer(
        "이번 주와 지난 주 주문 수", snapshot([orders]),
        client=FakeModel(spec.model_dump(mode="json")), model_id="m",
        run_sql=lambda *a: QueryResult(["m0", "m1"], [[None, "456"]], 0),
        today=date(2026, 10, 22), check=False,
    )  # fmt: skip
    assert found.rows and found.rows[0][-1] == "456"
