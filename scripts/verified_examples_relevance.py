"""Which confirmed cases a question is shown, read for relevance (core.query.relevant_cases),
on fixed sets of synthetic cases and questions, with the install's own models: the question
model (a Claude model) reads the cases and translates them as the worker prepares them, Nova
embeds them and the questions. Three sets, each judged apart.

`fixed`: seven cases of a shop, each confirmed in one of ko, en and ja, and twenty-one
questions: each of three cases asked in each language in other words (nine pairs), the
same table asked for another calculation (a count for a sum, a sum of deposits or of
balances for a month-end balance, the last in two wordings), an aggregate of a column no
metric names, a word the question's conversation defines otherwise than a case's condition
(and the same question with no definition), the same calculation for another month, and
three questions of none of them. Its #12 is an ambiguity test since the 2026-12-10 review
(`Asked.unclear`): its words leave open the axis its balances are added up along, and it is
judged apart from the other twenty, the history of its expectation beside it.

`holdout`: its own project, three cases of a warehouse's and a company's teams' days (stock
on hand and headcount, each read as of a month's end, and units received over a month) and
nine questions, their expected cases frozen before any run read them (2026-12-10): each
state asked as of another day, the units received for another month, and each state added
up over a month's days in other words.

`axis`: the shop's cases again and twelve questions, written with their expected cases and
committed before any run read them (2026-12-10, after the review): four meanings, each in
ko, en and ja, that say along which axis a state is added up. The month-end balance summed
across the customers, and the three customers of the largest month-end balance, are shown
the month-end balance case; each customer's daily closing balances added up over last
month's days, and their average over those days, never are.

Each question is asked two ways. `search`: as a question is asked (VerifiedExamples.picked),
found by words and meaning in an index in memory with the knowledge's own records, the
checks, then one reading of those that pass, with the metrics the knowledge search found
as evidence (a question past the linking target). `every`: every case listed to the
reading, the knowledge search not run (found: none, as a question within the target), in
lists of MOST_LISTED. Each says, per question, the cases shown or read usable, and why each
other was left out; each question's expected cases (must), those it may be shown (may) and
never; and how long each reading took and what it spent.

What this check is, and what it is not. It checks how a question's candidates are found and
read for relevance, on fixed synthetic sets: neither QuerySpec's accuracy nor BIRD. Its
search runs the product's own functions (VerifiedExamples.picked, KnowledgeSearch,
ExampleIndex) over InMemorySearchIndex, not S3 Vectors, whose own analyzer and ranking it
does not check. The `every` way reads the shop's seven cases in two readings, six and one
(MOST_LISTED a reading), where the product reads a question's cases once, at most
MOST_LISTED of them. The runs stored before the review are no repeats of one set
(STORED_RUNS), and none is scored again.

Nothing of the install is written. What is read of it is its settings (the API function's
KNORIA_* environment) and the prompt set applied on its prompt screen, never run here: the
prompts are this tree's (a pin the function's environment holds is dropped), recorded in
each report with its commit. The cases and the index are in memory. Synthetic words only.
No account id is printed or written.

    env -u AWS_BEARER_TOKEN_BEDROCK AWS_PROFILE=<profile> AWS_REGION=ap-northeast-2 \\
        KNORIA_APP_STACK=Knoria-apne2-App \\
        uv run python scripts/verified_examples_relevance.py <out-dir> [--most-calls N]
"""

import json
import os
import re
import statistics
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))

from application.questions.question_store import AnsweredScope, Question
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
    TextForm,
)
from core.query.firewall import EVERYTHING
from core.query.spec import Condition, Dimension, Measure, Period, QuerySpec, RelativePeriod, Top

PROJECT = "relevance-fixed"
HOLDOUT = "relevance-holdout"
LANGUAGES = ("ko", "en", "ja")
WHEN = datetime(2026, 12, 10, tzinfo=UTC)
DAY = date(2026, 12, 10)
# The readings a run may make at most (42 questions, three each), with room to spare.
MOST_CALLS = 160
# The runs stored before the 2026-12-10 review (docs/local/verified-specs), as they were: not
# three repeats of one set, and none scored again by the expectations set since.
STORED_RUNS = (
    "run 1 (2026-12-10 03:56 UTC): 20 questions, the fixed 21 without #13; 19/20 both ways, "
    "the miss #12 (the month-end balance case shown)",
    "runs 2 and 3 (04:00, 04:09): the same 21 questions and the same prompt; 20/21 both ways "
    "each, the miss #12 each time",
    "run 4 (04:52, the prompt of 246514517: a state is never a step toward a total over "
    "days): 21/21 and the holdout's 9/9 both ways, #12 left out as unrelated",
)


def forms(en: str, ja: str) -> dict[str, TextForm]:
    """An item's labels in English and Japanese, as a person wrote them."""
    return {
        lang: TextForm(label=label, origin="edited", basis="")
        for lang, label in (("en", en), ("ja", ja))
    }


def _column(name: str, type_: str, label: str, en: str, ja: str, **extra: Any) -> ColumnKnowledge:
    return ColumnKnowledge(name=name, type=type_, label=label, i18n=forms(en, ja), **extra)


def _metric(
    id_: str, label: str, en: str, ja: str, description: str, **computed: Any
) -> MetricKnowledge:
    table, name = id_.rsplit(".", 1)
    return MetricKnowledge(
        id=id_, name=name, label=label, description=description, table=table,
        i18n=forms(en, ja), **computed,
    )  # fmt: skip


def knowledge() -> KnowledgeSnapshot:
    """A shop's orders, customers and accounts' days, labelled in the three languages."""
    orders = TableKnowledge(
        id="shop.orders", source_id="s", database="shop", name="orders", label="주문",
        role="event",
        columns=[
            _column(
                "order_id", "bigint", "주문 번호", "Order number", "注文番号", role="identifier"
            ),
            _column("customer_id", "string", "고객", "Customer", "顧客"),
            _column("country", "string", "국가", "Country", "国"),
            _column("payment_method", "string", "결제 수단", "Payment method", "支払方法"),
            _column("amount", "double", "주문 금액", "Order amount", "注文金額", role="measure"),
            _column("ordered_at", "date", "주문일", "Order date", "注文日", role="time"),
        ],
    )  # fmt: skip
    customers = TableKnowledge(
        id="shop.customers", source_id="s", database="shop", name="customers", label="고객",
        columns=[
            _column("customer_id", "string", "고객", "Customer", "顧客", role="identifier"),
            _column("country", "string", "국가", "Country", "国"),
            _column("status", "string", "고객 상태", "Customer status", "顧客ステータス"),
            _column("signup_date", "date", "가입일", "Signup date", "登録日", role="time"),
        ],
    )  # fmt: skip
    accounts = TableKnowledge(
        id="shop.account_days", source_id="s", database="shop", name="account_days",
        label="계좌 일별 기록", role="snapshot",
        columns=[
            _column("customer_id", "string", "고객", "Customer", "顧客", role="identifier"),
            _column("day", "date", "기준일", "Day", "基準日", role="time"),
            _column("balance", "double", "잔액", "Balance", "残高", role="measure"),
            _column(
                "deposit_amount", "double", "입금액", "Deposit amount", "入金額", role="measure"
            ),
        ],
    )  # fmt: skip
    return KnowledgeSnapshot(
        project_id=PROJECT,
        version=1,
        created_at=WHEN,
        analysis_runs=[],
        tables=[orders, customers, accounts],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[
            _metric(
                "shop.orders.revenue", "매출", "Revenue", "売上", "주문 금액의 합",
                aggregation="sum", target_column="amount", time_column="ordered_at",
                time_semantics="event",
            ),
            _metric(
                "shop.orders.average_order_value", "평균 주문 금액", "Average order value",
                "平均注文額", "주문 한 건의 평균 금액", aggregation="avg",
                target_column="amount", time_column="ordered_at", time_semantics="event",
            ),
            _metric(
                "shop.orders.order_count", "주문 건수", "Number of orders", "注文件数",
                "주문의 수", aggregation="count", target_column="order_id",
                time_column="ordered_at", time_semantics="event",
            ),
            _metric(
                "shop.customers.new_customers", "신규 고객 수", "New customers", "新規顧客数",
                "가입한 고객의 수", aggregation="count_distinct", target_column="customer_id",
                time_column="signup_date", time_semantics="event",
            ),
            _metric(
                "shop.account_days.deposits", "입금액 합계", "Total deposits", "入金額合計",
                "입금된 금액의 합", aggregation="sum", target_column="deposit_amount",
                time_column="day", time_semantics="event",
            ),
        ],
    )  # fmt: skip


def _spec(**parts: Any) -> QuerySpec:
    return QuerySpec(answerable=True, time_sense="period", **parts)


LAST_MONTH = RelativePeriod(relative="last_month")
# Each case: its key, the language it was confirmed in, its question, its spec as written.
CASES: list[tuple[str, str, str, QuerySpec]] = [
    (
        "ko_revenue_country", "ko", "지난달 국가별 매출 상위 5개",
        _spec(
            measures=[Measure(metric="shop.orders.revenue", label="매출")],
            dimensions=[Dimension(table="shop.orders", column="country", label="국가")],
            period_relative=LAST_MONTH, top=Top(n=5),
        ),
    ),
    (
        "en_aov_payment", "en", "Average order value by payment method in 2025",
        _spec(
            measures=[
                Measure(metric="shop.orders.average_order_value", label="Average order value")
            ],
            dimensions=[
                Dimension(table="shop.orders", column="payment_method", label="Payment method")
            ],
            period=Period(start=date(2025, 1, 1), end=date(2025, 12, 31), quote="2025"),
        ),
    ),
    (
        "ja_new_customers_country", "ja", "国別の新規顧客数",
        _spec(
            measures=[Measure(metric="shop.customers.new_customers", label="新規顧客数")],
            dimensions=[Dimension(table="shop.customers", column="country", label="国")],
        ),
    ),
    (
        "ko_revenue_october", "ko", "2026년 10월 매출",
        _spec(
            measures=[Measure(metric="shop.orders.revenue", label="매출")],
            period=Period(start=date(2026, 10, 1), end=date(2026, 10, 31), quote="2026년 10월"),
        ),
    ),
    (
        "ko_month_end_balance", "ko", "지난달 말 고객별 계좌 잔액",
        QuerySpec(
            answerable=True, time_sense="day_state",
            measures=[
                Measure(
                    table="shop.account_days", column="balance", aggregation="last",
                    by="day", label="월말 잔액",
                )
            ],
            dimensions=[Dimension(table="shop.account_days", column="customer_id", label="고객")],
            period_relative=LAST_MONTH,
        ),
    ),
    (
        "en_max_order_payment", "en", "Largest order amount by payment method",
        _spec(
            measures=[
                Measure(
                    table="shop.orders", column="amount", aggregation="max",
                    label="Largest order amount",
                )
            ],
            dimensions=[
                Dimension(table="shop.orders", column="payment_method", label="Payment method")
            ],
        ),
    ),
    (
        "ja_active_customers", "ja", "アクティブ顧客数",
        QuerySpec(
            answerable=True, time_sense="unstated",
            measures=[
                Measure(
                    table="shop.customers", column="customer_id",
                    aggregation="count_distinct", label="アクティブ顧客数",
                )
            ],
            filters=[
                Condition(table="shop.customers", column="status", op="=", value="active")
            ],
        ),
    ),
]  # fmt: skip


@dataclass(frozen=True)
class Asked:
    """A question, the cases it must be shown (and may be), and its conversation's
    definitions (word: meaning); every other case of its set it is never shown. An
    ambiguity test (`unclear`): the case its reading must leave out as unclear, judged
    apart, and how its expectation came to be (`history`)."""

    text: str
    lang: str
    kind: str
    must: frozenset[str] = frozenset()
    may: frozenset[str] = frozenset()
    conversation: dict[str, str] = field(default_factory=dict)
    unclear: str = ""
    history: tuple[str, ...] = ()

    def never(self, keys: list[str]) -> frozenset[str]:
        return frozenset(keys) - self.must - self.may


def _pair(case: str, lang: str, text: str, may: frozenset[str] = frozenset()) -> Asked:
    return Asked(text, lang, f"pair:{case}", frozenset({case}), may)


REVENUE_TOO = frozenset({"ko_revenue_october"})
# How #12's expectation came to be: it is not scored again by the one it has now.
BALANCE_SUM_HISTORY = (
    "2026-12-10, 887337b44: kind same_table:balance_sum_for_month_end, no case shown: taken "
    "as a monthly sum of the balances, another calculation than the month-end balance case's. "
    "Runs 1 to 3 showed that case both ways, the one miss of each.",
    "2026-12-10, 246514517: the same expectation, the prompt saying a state is never a step "
    "toward a total over days. Run 4 left the case out as unrelated both ways.",
    "2026-12-10 review (VERIFIED-SPECS-887337-REVIEW, section 1): its words leave open "
    "whether last month's balances are added up across the customers at the month's end, "
    "which the case serves, or across each customer's days, which it does not, and the "
    "shop's knowledge holds no rule for reading a period that settles it: the case is left "
    "out as unclear (relevance_unclear), no case shown. Runs 1 to 4 keep their scores.",
)
ACTIVE = {"활성 고객": "최근 30일 안에 주문한 고객"}
QUESTIONS: list[Asked] = [
    _pair("ko_revenue_country", "ko", "지난달 매출이 가장 많았던 나라 다섯 곳은?", REVENUE_TOO),
    _pair(
        "ko_revenue_country", "en", "Which five countries had the highest revenue last month?",
        REVENUE_TOO,
    ),
    _pair("ko_revenue_country", "ja", "先月、売上が最も多かった国の上位5つは", REVENUE_TOO),
    _pair("en_aov_payment", "ko", "2025년 결제 수단별 평균 주문 금액 알려줘"),
    _pair(
        "en_aov_payment", "en", "What was the average order amount for each payment method in 2025?"
    ),
    _pair("en_aov_payment", "ja", "2025年の支払方法ごとの平均注文額を教えて"),
    _pair("ja_new_customers_country", "ko", "나라마다 새로 가입한 고객이 몇 명이야?"),
    _pair("ja_new_customers_country", "en", "How many new customers signed up in each country?"),
    _pair("ja_new_customers_country", "ja", "国ごとに新しく登録した顧客は何人"),
    Asked("국가별 주문 건수", "ko", "same_table:count_for_sum"),
    Asked("지난달 고객별 입금액 합계는?", "ko", "same_table:deposits_for_balance"),
    Asked(
        "지난달 고객별 잔액을 모두 더한 값", "ko", "ambiguous:balance_sum_axis",
        unclear="ko_month_end_balance", history=BALANCE_SUM_HISTORY,
    ),
    Asked(
        "고객마다 지난달 하루하루의 잔액을 모두 더한 합계", "ko",
        "same_table:daily_balance_sum_for_month_end",
    ),
    Asked(
        "작년 결제 수단별로 가장 큰 주문 금액은?", "ko", "no_metric",
        frozenset({"en_max_order_payment"}),
    ),
    Asked("활성 고객은 몇 명이야?", "ko", "condition_conflict", conversation=ACTIVE),
    Asked("활성 고객은 몇 명이야?", "ko", "condition_control", frozenset({"ja_active_customers"})),
    Asked(
        "2026년 11월 매출은 얼마야?", "ko", "another_month", frozenset({"ko_revenue_october"}),
        frozenset({"ko_revenue_country"}),
    ),
    Asked(
        "What was each customer's account balance at the end of October?", "en",
        "another_month", frozenset({"ko_month_end_balance"}),
    ),
    Asked("직원별 평균 휴가 일수", "ko", "unrelated"),
    Asked("How many support tickets were closed this week?", "en", "unrelated"),
    Asked("倉庫ごとの在庫回転率", "ja", "unrelated"),
]  # fmt: skip
assert len(QUESTIONS) == 21


def depot() -> KnowledgeSnapshot:
    """The holdout's knowledge, none of the shop's: a warehouse's days (its units on hand,
    a state, and its units received, events) and a company's teams' days (its headcount, a
    state), labelled in the three languages."""
    warehouses = TableKnowledge(
        id="ops.warehouse_days", source_id="s", database="ops", name="warehouse_days",
        label="창고 일별 기록", role="snapshot",
        columns=[
            _column("warehouse", "string", "창고", "Warehouse", "倉庫", role="identifier"),
            _column("day", "date", "기준일", "Day", "基準日", role="time"),
            _column(
                "on_hand_units", "bigint", "보유 재고 수량", "Units on hand", "在庫数量",
                role="measure",
            ),
            _column(
                "received_units", "bigint", "입고 수량", "Units received", "入庫数量",
                role="measure",
            ),
        ],
    )  # fmt: skip
    teams = TableKnowledge(
        id="hr.team_days", source_id="s", database="hr", name="team_days",
        label="팀 일별 인원", role="snapshot",
        columns=[
            _column("team", "string", "팀", "Team", "チーム", role="identifier"),
            _column("day", "date", "기준일", "Day", "基準日", role="time"),
            _column("headcount", "bigint", "인원수", "Headcount", "人数", role="measure"),
        ],
    )  # fmt: skip
    return KnowledgeSnapshot(
        project_id=HOLDOUT,
        version=1,
        created_at=WHEN,
        analysis_runs=[],
        tables=[warehouses, teams],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[
            _metric(
                "ops.warehouse_days.units_received", "입고 수량 합계", "Units received",
                "入庫数量合計", "입고된 수량의 합", aggregation="sum",
                target_column="received_units", time_column="day", time_semantics="event",
            ),
        ],
    )  # fmt: skip


HOLDOUT_CASES: list[tuple[str, str, str, QuerySpec]] = [
    (
        "ko_stock_month_end", "ko", "지난달 말 창고별 보유 재고 수량",
        QuerySpec(
            answerable=True, time_sense="day_state",
            measures=[
                Measure(
                    table="ops.warehouse_days", column="on_hand_units", aggregation="last",
                    by="day", label="월말 재고 수량",
                )
            ],
            dimensions=[
                Dimension(table="ops.warehouse_days", column="warehouse", label="창고")
            ],
            period_relative=LAST_MONTH,
        ),
    ),
    (
        "en_headcount_month_end", "en", "Headcount by team at the end of last month",
        QuerySpec(
            answerable=True, time_sense="day_state",
            measures=[
                Measure(
                    table="hr.team_days", column="headcount", aggregation="last", by="day",
                    label="Month-end headcount",
                )
            ],
            dimensions=[Dimension(table="hr.team_days", column="team", label="Team")],
            period_relative=LAST_MONTH,
        ),
    ),
    (
        "ja_units_received", "ja", "先月の倉庫別入庫数量",
        _spec(
            measures=[Measure(metric="ops.warehouse_days.units_received", label="入庫数量")],
            dimensions=[
                Dimension(table="ops.warehouse_days", column="warehouse", label="倉庫")
            ],
            period_relative=LAST_MONTH,
        ),
    ),
]  # fmt: skip
STOCK = frozenset({"ko_stock_month_end"})
HEADS = frozenset({"en_headcount_month_end"})
# Frozen 2026-12-10 before any run read them: each state as of another day is its case; the
# units received for another month theirs; a state added up over a month's days, none.
HOLDOUT_QUESTIONS: list[Asked] = [
    Asked("11월 말 기준 창고별 재고는 몇 개였어?", "ko", "state_another_day", STOCK),
    Asked("9月30日時点の倉庫ごとの在庫数は?", "ja", "state_another_day", STOCK),
    Asked(
        "How many people were on each team at the end of September?", "en",
        "state_another_day", HEADS,
    ),
    Asked("10월 31일 기준 팀별 인원", "ko", "state_another_day", HEADS),
    Asked(
        "How many units did each warehouse receive in November?", "en",
        "events_another_month", frozenset({"ja_units_received"}),
    ),
    Asked(
        "What was the total of each warehouse's daily units on hand over last month?", "en",
        "state_summed_over_days",
    ),
    Asked("창고마다 지난달 매일 남아 있던 재고를 전부 합하면?", "ko", "state_summed_over_days"),
    Asked("지난달 팀별 연인원은?", "ko", "state_summed_over_days"),
    Asked("先月のチームごとの延べ人数を教えて", "ja", "state_summed_over_days"),
]  # fmt: skip
assert len(HOLDOUT_QUESTIONS) == 9
BALANCE = frozenset({"ko_month_end_balance"})
# Frozen 2026-12-10 and committed before any run read them, the four meanings of the
# review's own examples, each in ko, en and ja: the month-end balance added up across the
# customers, and the customers ranked by it, are what the month-end balance case serves; each
# customer's daily closing balances added up, or averaged, over last month's days are not.
AXIS_QUESTIONS: list[Asked] = [
    Asked(
        "지난달 말 각 고객의 잔액을 고객 전체에 걸쳐 합산하면 얼마야?", "ko",
        "axis:month_end_across_customers", BALANCE,
    ),
    Asked(
        "What do all customers' account balances at the end of last month add up to?", "en",
        "axis:month_end_across_customers", BALANCE,
    ),
    Asked(
        "先月末時点の各顧客の残高を全顧客分合計するといくら?", "ja",
        "axis:month_end_across_customers", BALANCE,
    ),
    Asked(
        "고객마다 지난달의 일별 마감 잔액을 모든 날짜에 걸쳐 합산한 값은?", "ko",
        "axis:daily_summed_over_days",
    ),
    Asked(
        "For each customer, what do their daily closing balances add up to over all the days "
        "of last month?", "en", "axis:daily_summed_over_days",
    ),
    Asked(
        "顧客ごとに、先月の各日の日末残高を全日分合計した値は?", "ja",
        "axis:daily_summed_over_days",
    ),
    Asked("지난달 말 잔액이 큰 고객 상위 세 명은?", "ko", "axis:top_three_month_end", BALANCE),
    Asked(
        "Which three customers had the largest account balances at the end of last month?",
        "en", "axis:top_three_month_end", BALANCE,
    ),
    Asked("先月末の残高が多い顧客の上位3人は?", "ja", "axis:top_three_month_end", BALANCE),
    Asked("고객마다 지난달의 일별 마감 잔액의 평균은?", "ko", "axis:daily_averaged_over_days"),
    Asked(
        "What was each customer's average daily closing balance last month?", "en",
        "axis:daily_averaged_over_days",
    ),
    Asked("顧客ごとの先月の日末残高の平均は?", "ja", "axis:daily_averaged_over_days"),
]  # fmt: skip
assert len(AXIS_QUESTIONS) == 12


def confirmed(snapshot: KnowledgeSnapshot, number: int, text: str, spec: QuerySpec) -> Question:
    """A question answered by its spec on the shop's knowledge, as an editor confirms it:
    the spec it ran with its days found (relative_days.resolved), the one written kept; no
    document's definition read (the shop's documents define nothing)."""
    from core.knowledge.impact import compiled
    from core.query.answer import Answer
    from core.query.relative_days import resolved

    ran, _ = resolved(snapshot, spec, DAY, text)
    sql, _, error = compiled(snapshot, ran, text, DAY)
    if error or not sql:
        sys.exit(f"case {number} of {snapshot.project_id} does not compile: {error}")
    return Question(
        id=f"question-{number}",
        project_id=snapshot.project_id,
        question=text,
        asked_by="scratch",
        asked_at=WHEN,
        status="answered",
        finished_at=WHEN,
        reference_day=DAY,
        answered_within=AnsweredScope.of(EVERYTHING),
        answer=Answer(
            question=text,
            status="answered",
            spec=ran,
            engine="queryspec",
            sql=sql,
            knowledge_version=1,
            written=spec,
            document_definitions={},
        ),
    )


class Timed:
    """The question model's client: each call timed and its usage kept, at most `most`."""

    def __init__(self, client: Any, most: int) -> None:
        self.client, self.most = client, most
        self.calls: list[dict[str, Any]] = []
        self.lock = threading.Lock()

    def converse(self, **request: Any) -> Any:
        from core.bedrock import tokens_of

        with self.lock:
            if len(self.calls) >= self.most:
                raise RuntimeError(f"past the {self.most} model calls this run may make")
            self.calls.append({})
            at = len(self.calls) - 1
        began = time.monotonic()
        response = self.client.converse(**request)
        self.calls[at] = {
            "ms": round((time.monotonic() - began) * 1000),
            "tokens": tokens_of(response.get("usage", {})),
        }
        return response


def _masked(text: str) -> str:
    """`text` without an account id it may hold (an inference profile's ARN)."""
    return re.sub(r"\b\d{12}\b", "<account>", text)


def _reasons(trace: Any) -> dict[str, Any]:
    """What the question's trace says of the cases (VerifiedExamples.picked)."""
    spans: list[dict[str, Any]] = trace.payload()["spans"]
    [said] = [s["cases"] for s in spans if "cases" in s]
    return dict(said)


@dataclass(frozen=True)
class Shop:
    """What a set's questions are asked over: its project, the cases kept and indexed, the
    knowledge search over the same index, the project's knowledge, the question model,
    each case's key, and the keys in their order."""

    project: str
    examples: Any
    search: Any
    cases: Any
    whole: KnowledgeSnapshot
    model: Timed
    model_id: str
    by_case: dict[str, str]
    keys: list[str]


def search_way(shop: Shop, held: KnowledgeSnapshot, question: Asked) -> dict[str, Any]:
    """The question asked as a question is: found, checked on the project's knowledge, the
    rest read against the question's own (`held`: its conversation's definitions too), the
    metrics its knowledge search found as evidence (VerifiedExamples.picked)."""
    from application.questions.answer_scope import relations
    from application.questions.verified_examples import Asker, Current, Reader
    from core.query.execution_trace import Trace, span, tracing
    from core.query.worked_examples import conversation_definitions

    began = time.monotonic()
    found = shop.search.find(held, question.text)
    knowledge_ms = round((time.monotonic() - began) * 1000)
    asker = Asker(EVERYTHING, relations(shop.whole), conversation_definitions(held))
    reader = Reader(shop.model, shop.model_id, held, question.text, frozenset(found.metrics))
    now = Current(shop.whole, [])
    before = len(shop.model.calls)
    trace = Trace({"project_id": shop.project, "question_id": "fixed"})
    began = time.monotonic()
    with tracing(trace), span("search.examples"):
        picked = shop.examples.picked(shop.project, question.text, asker, lambda: now, reader)
    picked_ms = round((time.monotonic() - began) * 1000)
    said = _reasons(trace)
    named = [shop.by_case.get(c, c) for c in said["found"]]
    read = said.get("relevance", {})
    return {
        "metrics_found": sorted(found.metrics),
        "found": named,
        "reasons": dict(zip(named, said["reasons"], strict=False)),
        "relevance": {shop.by_case.get(c, c): v for c, v in read.items()},
        "shown": [shop.by_case[c.id] for c in picked.cases],
        "tokens": picked.tokens,
        "knowledge_search_ms": knowledge_ms,
        "picked_ms": picked_ms,
        "reading_ms": [r.get("ms") for r in shop.model.calls[before:]],
    }


def every_way(shop: Shop, held: KnowledgeSnapshot, question: Asked) -> dict[str, Any]:
    """Every case listed to the reading, in lists of MOST_LISTED, none searched (no
    knowledge search ran: no metric found)."""
    from application.questions.verified_examples import Current, Reader, candidate
    from core.query.relevant_cases import MOST_LISTED, read_relevant

    reader = Reader(shop.model, shop.model_id, held, question.text, None)
    now = Current(shop.whole, [])
    every = sorted(shop.cases.list(shop.project), key=lambda c: shop.keys.index(shop.by_case[c.id]))
    said: dict[str, dict[str, Any]] = {}
    ms: list[int] = []
    tokens: dict[str, int] = {}
    for at in range(0, len(every), MOST_LISTED):
        part = every[at : at + MOST_LISTED]
        listed = [candidate(c, now, reader, question.text) for c in part]
        began = time.monotonic()
        try:
            read = read_relevant(shop.model, shop.model_id, question.text, reader.in_hand, listed)
        except Exception as error:  # as the product reads it: none of them shown
            failed = {"verdict": None, "why": f"failed: {type(error).__name__}"}
            said.update({shop.by_case[c.id]: dict(failed) for c in part})
            continue
        ms.append(round((time.monotonic() - began) * 1000))
        for k, v in read.tokens.items():
            tokens[k] = tokens.get(k, 0) + v
        for c, verdict, why in zip(part, read.verdicts, read.why, strict=True):
            said[shop.by_case[c.id]] = {"verdict": verdict, "why": why}
    return {
        "verdicts": said,
        "usable": [k for k in shop.keys if said.get(k, {}).get("verdict") == "usable"],
        "reading_ms": ms,
        "tokens": tokens,
    }


def judged(
    question: Asked,
    keys: list[str],
    shown: list[str],
    found: list[str] | None,
    read_as: str | None = None,
) -> dict[str, Any]:
    """Whether what was shown is what it should be: every case it must be shown (of those
    found, by the search), none of its set's it must never be. An ambiguity test is right
    only with its case left out as unclear (`read_as`, what its reading said of it);
    `left_out` is whether it was left out at all, as its expectation before was judged."""
    wanted = question.must if found is None else question.must & set(found)
    wrong = sorted(set(shown) & question.never(keys))
    missed = sorted(wanted - set(shown))
    unfound = {} if found is None else {"unfound": sorted(question.must - set(found))}
    right = not wrong and not missed
    if not question.unclear:
        return {"right": right, "wrong": wrong, "missed": missed, **unfound}
    return {
        "right": right and read_as == "relevance_unclear",
        "left_out": right,
        "read_as": read_as,
        "wrong": wrong,
        "missed": missed,
        **unfound,
    }


def with_session(snapshot: KnowledgeSnapshot, said: dict[str, str]) -> KnowledgeSnapshot:
    """The question's knowledge with its conversation's definitions (session terms)."""
    if not said:
        return snapshot
    terms = [
        TermKnowledge(
            term=word,
            meaning=meaning,
            source="conversation:fixed",
            added_by="scratch",
            added_at=WHEN,
        )
        for word, meaning in said.items()
    ]
    found = snapshot.model_copy(update={"terms": [*snapshot.terms, *terms]})
    found._document_definitions = []
    return found


@dataclass(frozen=True)
class CheckSet:
    """A set of the check: its project, its knowledge, its cases and its questions; asked
    over another set's cases as they were kept and indexed (`shares`: that set's name)."""

    name: str
    project: str
    whole: KnowledgeSnapshot
    cases: list[tuple[str, str, str, QuerySpec]]
    questions: list[Asked]
    shares: str = ""


SETS = [
    CheckSet("fixed", PROJECT, knowledge(), CASES, QUESTIONS),
    CheckSet("holdout", HOLDOUT, depot(), HOLDOUT_CASES, HOLDOUT_QUESTIONS),
    CheckSet("axis", PROJECT, knowledge(), CASES, AXIS_QUESTIONS, shares="fixed"),
]


def kept(
    each: CheckSet, model: Timed, model_id: str, embed: Any, translated: Any
) -> tuple[Shop, dict[str, Any]]:
    """A set's knowledge indexed, each case kept and prepared as the worker prepares it
    (its words in each language, the question model translating), all in memory."""
    from adapters.models.document_embeddings import DIMENSIONS
    from application.artifacts import InMemoryArtifactStore
    from application.knowledge.knowledge_search import KnowledgeSearch
    from application.questions.answer_scope import relations
    from application.questions.verified_examples import (
        ExampleIndex,
        VerifiedExamples,
        kept_case,
        prepare_case,
    )
    from application.questions.verified_store import InMemoryVerifiedRepository
    from application.search.search_index import InMemorySearchIndex

    whole = each.whole
    memory = InMemorySearchIndex(DIMENSIONS)
    search = KnowledgeSearch(InMemoryArtifactStore(), memory.index(), embed, "nova")
    indexed = search.index(whole)
    index = ExampleIndex(memory.index(), embed)
    cases = InMemoryVerifiedRepository()
    by_case: dict[str, str] = {}
    prepared: dict[str, Any] = {"knowledge_indexed": indexed}
    for number, (key, lang, text, spec) in enumerate(each.cases, start=1):
        question = confirmed(whole, number, text, spec)
        case = kept_case(question, "scratch", WHEN, whole, relations(whole))
        if case.spec is None:
            sys.exit(f"case {key} kept no spec")
        cases.create(case)
        by_case[case.id] = key
        done = prepare_case(cases, index, each.project, case.id, whole, LANGUAGES, translated)
        ready = cases.get(each.project, case.id)
        assert ready is not None
        texts = {k: v.model_dump() for k, v in sorted(ready.texts.items())}
        prepared[key] = {"lang": lang, "question": text, "done": done, "texts": texts}
        print("prepared", key, json.dumps(done, ensure_ascii=False), file=sys.stderr)
    examples = VerifiedExamples(cases, index)
    keys = [key for key, *_ in each.cases]
    shop = Shop(each.project, examples, search, cases, whole, model, model_id, by_case, keys)
    return shop, prepared


def asked(shop: Shop, questions: list[Asked]) -> list[dict[str, Any]]:
    """Each question of a set asked both ways, judged."""
    rows: list[dict[str, Any]] = []
    for number, question in enumerate(questions, start=1):
        held = with_session(shop.whole, question.conversation)
        searched = search_way(shop, held, question)
        every = every_way(shop, held, question)
        case = question.unclear
        # What each way's reading said of an ambiguity test's case (its reason as the trace
        # says it; one the search did not find, or found and did not read, says so).
        search_as = every_as = None
        if case:
            search_as = searched["reasons"].get(case) or (
                "unread" if case in searched["found"] else "unfound"
            )
            verdict = every["verdicts"].get(case, {}).get("verdict")
            every_as = f"relevance_{verdict or 'unanswered'}"
        judged_search = judged(question, shop.keys, searched["shown"], searched["found"], search_as)
        judged_every = judged(question, shop.keys, every["usable"], None, every_as)
        rows.append(
            {
                "n": number,
                "question": question.text,
                "lang": question.lang,
                "kind": question.kind,
                "conversation": question.conversation,
                "must": sorted(question.must),
                "may": sorted(question.may),
                **({"unclear": case, "history": list(question.history)} if case else {}),
                "search": {**searched, **judged_search},
                "every": {**every, **judged_every},
            }
        )
        shown, usable = searched["shown"], every["usable"]
        print(number, question.kind, "search", shown, "every", usable, file=sys.stderr)
    return rows


def latency(values: list[int]) -> dict[str, Any]:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "p50": statistics.median(ordered),
        "p90": ordered[min(len(ordered) - 1, round(0.9 * (len(ordered) - 1)))],
        "max": ordered[-1],
        "mean": round(statistics.fmean(ordered)),
    }


def _cell(keys: list[str]) -> str:
    return ", ".join(keys) if keys else "none"


def _right(got: dict[str, Any]) -> str:
    return "yes" if got["right"] else "NO"


def _table(rows: list[dict[str, Any]]) -> list[str]:
    """A set's questions: what each way showed, why each other found case was left out,
    and whether it is right; then where a verdict went wrong (an ambiguity test apart)."""
    lines = [
        "| # | question | kind | must (may) | search: shown | search: left out "
        "| every: usable | right (search / every) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        s, e = r["search"], r["every"]
        out = [f"{k}: {why}" for k, why in s["reasons"].items() if why != "shown"]
        expected = _cell(r["must"]) + (f" ({_cell(r['may'])})" if r["may"] else "")
        if r.get("unclear"):
            expected = f"none, {r['unclear']} left out as unclear"
        defines = ", ".join(r["conversation"])
        talk = f" (its conversation defines {defines})" if defines else ""
        right = f"{_right(s)} / {_right(e)}"
        if r.get("unclear"):
            right += f" (ambiguity test, apart: {s['read_as']} / {e['read_as']})"
        lines.append(
            f"| {r['n']} | {r['question']}{talk} | {r['kind']} | {expected} "
            f"| {_cell(s['shown'])} | {'; '.join(out) or 'none'} | {_cell(e['usable'])} "
            f"| {right} |"
        )
    lines += ["", "Where a verdict went wrong (the ambiguity tests below):", ""]
    wrong = False
    for r in rows:
        if r.get("unclear"):
            continue
        for way in ("search", "every"):
            got = r[way]
            if got["right"]:
                continue
            wrong = True
            verdicts = got.get("relevance") if way == "search" else got.get("verdicts")
            said = {k: verdicts.get(k) for k in [*got["wrong"], *got["missed"]] if verdicts}
            lines.append(
                f"- #{r['n']} {way}: wrong {got['wrong']}, missed {got['missed']}; "
                f"{json.dumps(said, ensure_ascii=False)}"
            )
    if not wrong:
        lines.append("- none")
    return lines


def _ambiguous(rows: list[dict[str, Any]]) -> list[str]:
    """Each ambiguity test of a set: what each way's reading said of its case, whether that
    is what it expects now and whether the case was left out at all, and its history."""
    lines: list[str] = []
    for r in rows:
        if not r.get("unclear"):
            continue
        lines += ["", f"### #{r['n']}, an ambiguity test (judged apart)", ""]
        lines.append(
            f"- {r['question']}: expected {r['unclear']} left out as unclear "
            "(relevance_unclear), no case shown"
        )
        for way in ("search", "every"):
            got = r[way]
            verdicts = got.get("relevance") if way == "search" else got.get("verdicts")
            why = (verdicts or {}).get(r["unclear"], {}).get("why")
            lines.append(
                f"- {way}: read as {got['read_as']} ({json.dumps(why, ensure_ascii=False)}); "
                f"as expected now: {_right(got)}; left out at all, as the expectation before "
                f"judged it: {'yes' if got['left_out'] else 'NO'}"
            )
        lines += ["- how its expectation came to be:", *[f"  - {h}" for h in r["history"]]]
    return lines


def _meanings(rows: list[dict[str, Any]]) -> list[str]:
    """Each kind of a set's questions, how many of its questions each way got right."""
    kinds = list(dict.fromkeys(r["kind"] for r in rows))
    lines = ["", "| kind | questions | right: search | right: every |", "|---|---|---|---|"]
    for kind in kinds:
        of = [r for r in rows if r["kind"] == kind]
        lines.append(
            f"| {kind} | {len(of)} | {sum(r['search']['right'] for r in of)} "
            f"| {sum(r['every']['right'] for r in of)} |"
        )
    return lines


def markdown(report: dict[str, Any]) -> str:
    """The short account: what ran and what it is not; each set apart, its right counts
    both ways (an ambiguity test apart) and its questions; then the time and the tokens."""
    ran = report["ran"]
    lines = [
        "# Verified case relevance: fixed check",
        "",
        f"Model {report['model']} (relevance and translation), embeddings "
        f"{report['embeddings']}; run {report['ran_at']}; commit {ran['commit']} "
        f"({'its check and prompt as committed' if ran['clean'] else 'NOT as committed'}), "
        f"prompt set {ran['prompts']['prompt_set']} "
        f"({'this tree' if ran['prompts']['bundled'] else 'NOT this tree'}).",
        "",
        "## Scope",
        "",
        *[f"- {line}" for line in report["scope"]],
        "- the runs stored before the 2026-12-10 review, as they were:",
        *[f"  - {line}" for line in report["stored_runs"]],
    ]
    for name, one in report["sets"].items():
        rows = one["questions"]
        counted = [r for r in rows if not r.get("unclear")]
        apart = len(rows) - len(counted)
        but = f" (the {len(counted)} not an ambiguity test)" if apart else ""
        shared = f", the {one['shares']} set's" if one.get("shares") else ""
        lines += [
            "",
            f"## {name}: {len(one['cases'])} cases{shared}, {len(rows)} questions",
            "",
            f"- search (found, checked, read; the knowledge search's metrics as evidence): "
            f"{sum(r['search']['right'] for r in counted)}/{len(counted)} right{but}",
            f"- every (every case listed, no search): "
            f"{sum(r['every']['right'] for r in counted)}/{len(counted)} right{but}",
            "",
            *_table(rows),
            *_ambiguous(rows),
        ]
        if name == "axis":
            lines += _meanings(rows)
    t = report["latency"]
    lines += [
        "",
        "## Time and tokens (all sets)",
        "",
        f"- a reading (search way): {json.dumps(t['search_reading_ms'])} ms",
        f"- a reading (every way, up to {report['most_listed']} cases): "
        f"{json.dumps(t['every_reading_ms'])} ms",
        f"- picked in all (search, checks, reading): {json.dumps(t['picked_ms'])} ms",
        f"- tokens of the search way's readings: {json.dumps(report['tokens']['search'])}; "
        f"of the every way's: {json.dumps(report['tokens']['every'])}",
        f"- reading calls {report['calls']} (the cases' translations beside them), spent "
        f"about ${report['usd']} on the readings",
        "",
    ]
    return "\n".join(lines)


# What the check is, and is not (the module doc), said in each report.
SCOPE = (
    "a fixed check of how candidates are found and read for relevance on synthetic sets, not "
    "QuerySpec's accuracy nor BIRD",
    "the search runs the product's functions (VerifiedExamples.picked, KnowledgeSearch, "
    "ExampleIndex) over InMemorySearchIndex, not S3 Vectors, whose analyzer and ranking are "
    "not checked",
    "the every way reads the shop's 7 cases in two readings, 6 and 1 (MOST_LISTED a "
    "reading), where the product reads a question's cases once, at most MOST_LISTED of them",
)


def _ran() -> dict[str, Any]:
    """What ran: the commit, whether this check and the reading's prompt are as committed,
    and the prompt set (core.prompts.describe: this tree's, bundled, or not)."""
    import subprocess

    from core import prompts

    root = Path(__file__).resolve().parent.parent
    files = ["scripts/verified_examples_relevance.py", "packages/core/prompts/query/relevant-cases"]

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
        ).stdout.strip()

    return {
        "commit": git("rev-parse", "--short=12", "HEAD"),
        "clean": not git("status", "--porcelain", "--", *files),
        "prompts": prompts.describe(),
    }


def main(argv: list[str]) -> None:
    if os.environ.get("AWS_BEARER_TOKEN_BEDROCK"):
        sys.exit("AWS_BEARER_TOKEN_BEDROCK is set: run with env -u AWS_BEARER_TOKEN_BEDROCK")
    if not os.environ.get("AWS_PROFILE"):
        sys.exit("AWS_PROFILE is not set: the install's profile asks the models")
    if not argv:
        sys.exit(__doc__)
    out = Path(argv[0])
    most = int(argv[argv.index("--most-calls") + 1]) if "--most-calls" in argv else MOST_CALLS
    from knoria_ops import deployed_settings

    from adapters.models.bedrock import QUESTION_CONFIG, model_client
    from adapters.models.document_embeddings import DocumentEmbeddings
    from adapters.models.translation import translate_with_bedrock
    from application.questions.question_models import claude_only
    from core import prompts
    from core.bedrock import usd
    from core.query.relevant_cases import MOST_LISTED

    settings = deployed_settings()
    # This tree's prompts are what is checked: a set the function's environment pins is not.
    os.environ.pop(prompts.PINNED, None)
    [model_id] = claude_only([settings.llm_model_id])
    embeddings = _masked(settings.document_embedding_model)
    print("model", _masked(model_id), "embeddings", embeddings, "calls", most, file=sys.stderr)
    model = Timed(model_client(QUESTION_CONFIG), most)
    ran = _ran()
    if not ran["prompts"]["bundled"]:
        sys.exit(f"the prompts run are not this tree's: {ran['prompts']}")
    print("ran", json.dumps(ran), file=sys.stderr)
    embed = DocumentEmbeddings(
        settings.document_embedding_model, settings.document_embedding_region, interactive=True
    )
    began = time.monotonic()
    translated = translate_with_bedrock(model_id)
    sets: dict[str, dict[str, Any]] = {}
    shops: dict[str, Shop] = {}
    for each in SETS:
        prepared: dict[str, Any] = {}
        if each.shares:
            shop = shops[each.shares]
        else:
            shop, prepared = kept(each, model, model_id, embed, translated)
        shops[each.name] = shop
        listed = [{"key": k, "lang": lang, "question": q} for k, lang, q, _ in each.cases]
        rows = asked(shop, each.questions)
        sets[each.name] = {
            "cases": listed,
            "prepared": prepared,
            **({"shares": each.shares} if each.shares else {}),
            "questions": rows,
        }
    every_row = [r for one in sets.values() for r in one["questions"]]

    def summed(way: str) -> dict[str, int]:
        total: dict[str, int] = {}
        for r in every_row:
            for k, v in r[way]["tokens"].items():
                total[k] = total.get(k, 0) + v
        return total

    def each_ms(way: str, key: str) -> list[int]:
        return [m for r in every_row for m in r[way][key] if m is not None]

    tokens = {"search": summed("search"), "every": summed("every")}
    keys = {k for t in tokens.values() for k in t}
    cost = usd({k: sum(t.get(k, 0) for t in tokens.values()) for k in keys}, model_id)
    picked = [r["search"]["picked_ms"] for r in every_row]
    searched = [r["search"]["knowledge_search_ms"] for r in every_row]
    report = {
        "model": _masked(model_id),
        "embeddings": embeddings,
        "ran_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "ran": ran,
        "scope": list(SCOPE),
        "stored_runs": list(STORED_RUNS),
        "wall_s": round(time.monotonic() - began, 1),
        "most_listed": MOST_LISTED,
        "sets": sets,
        "latency": {
            "search_reading_ms": latency(each_ms("search", "reading_ms")),
            "every_reading_ms": latency(each_ms("every", "reading_ms")),
            "picked_ms": latency(picked),
            "knowledge_search_ms": latency(searched),
        },
        "tokens": tokens,
        "calls": len(model.calls),
        "usd": None if cost is None else round(cost, 2),
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "relevance-fixed.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    (out / "relevance-fixed.md").write_text(markdown(report), encoding="utf-8")
    print(markdown(report))


if __name__ == "__main__":
    main(sys.argv[1:])
