"""Confirmed cases found across languages on a deployed knowledge index
(application/questions/verified_examples.py), with the install's own services: three cases,
each confirmed in one of ko, en and ja, prepared as the worker prepares them (each question
translated by the knowledge's translator, the install's Claude model, its quoted values held
by marks; what each computes written by code in each language's labels), put in a scratch
project's knowledge index (the install's S3 Vectors bucket, its Nova embeddings), then each
asked in each language in other words than its own (nine pairs of the question's language
and the case's), and three questions of none of them. For each: the cases the search finds,
the right one's rank, by words or by meaning (its cosine, and the nearest other case's), and
the cases that pass the search and the checks (VerifiedExamples.picked, each read usable
here: which is relevant is a model's reading, scripts/verified_examples_relevance.py). Then
the same with no translation (each case in its own language alone): what meaning alone
finds across languages.

Adds only: two indexes of the scratch project's (knowledge-v1-<scratch>, -<scratch>-mono)
are written, nothing deleted; nothing else of the install is read but its settings.
Synthetic words only. The account the profile answers as must be `account`.

    KNORIA_APP_STACK=Knoria-apne2-App AWS_PROFILE=<profile> \\
        uv run python scripts/verified_examples_xlang.py <account> <scratch-project-id> <out.json>
"""

import json
import sys
import time
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))

from application.questions.question_store import AnsweredScope, Question
from application.questions.verified_store import VerifiedQuery
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TextForm,
)
from core.query.firewall import EVERYTHING
from core.query.spec import Dimension, Measure, Period, QuerySpec, RelativePeriod, Top

LANGUAGES = ("ko", "en", "ja")
WHEN = datetime(2026, 12, 10, tzinfo=UTC)
DAY = date(2026, 12, 10)
VISIBLE_S = 180.0


def forms(en: str, ja: str) -> dict[str, TextForm]:
    """An item's labels in English and Japanese, as a person wrote them."""
    return {
        lang: TextForm(label=label, origin="edited", basis="")
        for lang, label in (("en", en), ("ja", ja))
    }


def knowledge(project: str) -> KnowledgeSnapshot:
    """A shop's orders and customers, its labels in the three languages."""
    orders = TableKnowledge(
        id="shop.orders",
        source_id="s",
        database="shop",
        name="orders",
        label="주문",
        role="event",
        columns=[
            ColumnKnowledge(name="order_id", type="bigint", role="identifier", label="주문 번호"),
            ColumnKnowledge(
                name="country", type="string", label="국가", i18n=forms("Country", "国")
            ),
            ColumnKnowledge(
                name="payment_method",
                type="string",
                label="결제 수단",
                i18n=forms("Payment method", "支払方法"),
            ),
            ColumnKnowledge(name="amount", type="double", role="measure", label="주문 금액"),
            ColumnKnowledge(name="ordered_at", type="date", role="time", label="주문일"),
        ],
    )
    customers = TableKnowledge(
        id="shop.customers",
        source_id="s",
        database="shop",
        name="customers",
        label="고객",
        columns=[
            ColumnKnowledge(name="customer_id", type="string", role="identifier", label="고객"),
            ColumnKnowledge(
                name="country", type="string", label="국가", i18n=forms("Country", "国")
            ),
            ColumnKnowledge(name="signup_date", type="date", role="time", label="가입일"),
        ],
    )
    return KnowledgeSnapshot(
        project_id=project,
        version=1,
        created_at=WHEN,
        analysis_runs=[],
        tables=[orders, customers],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[
            MetricKnowledge(
                id="shop.orders.revenue",
                name="revenue",
                label="매출",
                description="주문 금액의 합",
                table="shop.orders",
                aggregation="sum",
                target_column="amount",
                time_column="ordered_at",
                i18n=forms("Revenue", "売上"),
            ),
            MetricKnowledge(
                id="shop.orders.average_order_value",
                name="average_order_value",
                label="평균 주문 금액",
                description="주문 한 건의 평균 금액",
                table="shop.orders",
                aggregation="avg",
                target_column="amount",
                time_column="ordered_at",
                i18n=forms("Average order value", "平均注文額"),
            ),
            MetricKnowledge(
                id="shop.customers.new_customers",
                name="new_customers",
                label="신규 고객 수",
                description="가입한 고객의 수",
                table="shop.customers",
                aggregation="count_distinct",
                target_column="customer_id",
                time_column="signup_date",
                i18n=forms("New customers", "新規顧客数"),
            ),
        ],
    )


# Each case: the language it was confirmed in, its question, its spec (as written).
CASES: list[tuple[str, str, QuerySpec]] = [
    (
        "ko",
        "지난달 국가별 매출 상위 5개",
        QuerySpec(
            answerable=True,
            measures=[Measure(metric="shop.orders.revenue", label="매출")],
            dimensions=[Dimension(table="shop.orders", column="country", label="국가")],
            period_relative=RelativePeriod(relative="last_month"),
            top=Top(n=5),
            time_sense="period",
        ),
    ),
    (
        "en",
        "Average order value by payment method in 2025",
        QuerySpec(
            answerable=True,
            measures=[
                Measure(metric="shop.orders.average_order_value", label="Average order value")
            ],
            dimensions=[
                Dimension(table="shop.orders", column="payment_method", label="Payment method")
            ],
            period=Period(start=date(2025, 1, 1), end=date(2025, 12, 31), quote="2025"),
            time_sense="period",
        ),
    ),
    (
        "ja",
        "国別の新規顧客数",
        QuerySpec(
            answerable=True,
            measures=[Measure(metric="shop.customers.new_customers", label="新規顧客数")],
            dimensions=[Dimension(table="shop.customers", column="country", label="国")],
            time_sense="period",
        ),
    ),
]
# Each case asked in each language, in other words than its own.
ASKED: dict[str, dict[str, str]] = {
    "ko": {
        "ko": "지난달 매출이 가장 많았던 나라 다섯 곳은?",
        "en": "Which five countries had the highest revenue last month?",
        "ja": "先月、売上が最も多かった国の上位5つは",
    },
    "en": {
        "ko": "2025년 결제 수단별 평균 주문 금액 알려줘",
        "en": "What was the average order amount for each payment method in 2025?",
        "ja": "2025年の支払方法ごとの平均注文額を教えて",
    },
    "ja": {
        "ko": "나라마다 새로 가입한 고객이 몇 명이야?",
        "en": "How many new customers signed up in each country?",
        "ja": "国ごとに新しく登録した顧客は何人",
    },
}
# Questions none of the cases computes.
UNRELATED: dict[str, str] = {
    "ko": "직원별 평균 휴가 일수",
    "en": "How many support tickets were closed this week?",
    "ja": "倉庫ごとの在庫回転率",
}


def confirmed(snapshot: KnowledgeSnapshot, number: int, text: str, spec: QuerySpec) -> Question:
    """A question answered by its spec on the shop's knowledge, as an editor confirms it:
    the spec it ran with its days found (relative_days.resolved), the one written kept."""
    from core.knowledge.impact import compiled
    from core.query.answer import Answer
    from core.query.relative_days import resolved

    ran, _ = resolved(snapshot, spec, DAY, text)
    sql, _, error = compiled(snapshot, ran, text, DAY)
    if error or not sql:
        sys.exit(f"case {number} does not compile: {error}")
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
            # The shop's knowledge holds no document's definition: none read.
            document_definitions={},
        ),
    )


def visible(index: Any, project: str, keys: list[str]) -> float:
    """Seconds until every record put is found by a search of the project's index."""
    from application.search.search_index import KNOWLEDGE, Eq

    began = time.monotonic()
    while not index.index_records.visible(KNOWLEDGE, keys, Eq("project_id", project)):
        if time.monotonic() - began > VISIBLE_S:
            sys.exit(f"{project}: the records put are not found after {VISIBLE_S:.0f} s")
        time.sleep(3)
    return round(time.monotonic() - began, 1)


def asked(
    index: Any,
    examples: Any,
    asker: Any,
    snapshot: KnowledgeSnapshot,
    project: str,
    question: str,
    wanted: str | None,
    by_case: dict[str, str],
) -> dict[str, Any]:
    """What the question finds: the cases in order, the wanted one's rank, its best word
    rank and cosine against the nearest other case's, the cases shown and how long."""
    from application.knowledge.knowledge_search import EXAMPLE
    from application.questions.verified_examples import NEAR, Current, Reader, ranked_cases
    from application.search.search_index import KNOWLEDGE, All, Eq, In, SearchQuery

    began = time.monotonic()
    from core.search.fusion import fuse

    vector = index.embed(question, "TEXT_RETRIEVAL")
    raw = index.index_records.search(
        KNOWLEDGE,
        SearchQuery(
            filter=All((Eq("project_id", project), In("kind", (EXAMPLE,)))),
            text=question,
            text_fields=("labels", "text"),
            vector=vector,
            size=20,
        ),
    )

    found_ms = round((time.monotonic() - began) * 1000)
    records = {case.id: case for case in examples.cases.list(project)}
    near = [hit for hit in raw.meaning if hit.score >= NEAR]
    channels = {"words": raw.words, "meaning": near}
    cases_by_key = {hit.key: hit.fields["item_id"] for hits in channels.values() for hit in hits}
    baseline: dict[str, list[str]] = {}
    for hit in fuse({name: [h.key for h in hits] for name, hits in channels.items()}):
        baseline.setdefault(cases_by_key[hit.key], []).append(hit.key)
    candidate = ranked_cases(
        raw.words, raw.meaning, lambda case: records[case].indexed if case in records else ()
    )

    def valid(ranking: Iterable[tuple[str, Iterable[str]]]) -> list[str]:
        return [
            by_case[case]
            for case, keys in ranking
            if case in records
            and not examples.excluded(records[case], keys, asker, Current(snapshot, []))
        ]

    order = valid(candidate)
    comparison = {}
    for arm, ordered in (("before", valid(baseline.items())), ("after", order)):
        rank = ordered.index(wanted) + 1 if wanted in ordered else None
        comparison[arm] = {
            "valid_candidates": len(ordered),
            "rank": rank,
            "recall_at_6": int(bool(rank and rank <= 6)) if wanted else None,
            "reciprocal_rank": (1 / rank if rank else 0) if wanted else None,
            "every_case_recall_at_3": int(bool(rank and rank <= 3)) if wanted else None,
        }
    channel_counts = {}
    for name, hits in (("words", raw.words), ("meaning", raw.meaning)):
        unique = len({hit.fields["item_id"] for hit in hits})
        channel_counts[name] = {
            "records": len(hits),
            "unique_cases": unique,
            "eligible_records": len(channels[name]),
            "duplicate_rate": 1 - unique / len(hits) if hits else None,
        }

    def best(hits: list[Any], mine: bool) -> tuple[int | None, float | None]:
        for rank, hit in enumerate(hits, start=1):
            case = by_case.get(str(hit.fields.get("item_id", "")), "?")
            if (case == wanted) == mine:
                return rank, round(hit.score, 4)
        return None, None

    words_rank, _ = best(raw.words, True)
    meaning_rank, cosine = best(raw.meaning, True)
    _, other_cosine = best(raw.meaning, False)
    began = time.monotonic()
    reader = Reader(EveryCase(), "every-case", snapshot, question)
    shown = examples.picked(project, question, asker, lambda: Current(snapshot, []), reader).cases
    picked_ms = round((time.monotonic() - began) * 1000)
    return {
        "question": question,
        "wanted": wanted,
        "comparison": comparison,
        "channels": channel_counts,
        "found": order,
        "rank": order.index(wanted) + 1 if wanted in order else None,
        "words_rank": words_rank,
        "meaning_rank": meaning_rank,
        "cosine": cosine,
        "nearest_other_cosine": other_cosine,
        "near_enough": NEAR,
        "shown": [by_case.get(c.id, c.id) for c in shown],
        "found_ms": found_ms,
        "picked_ms": picked_ms,
    }


class EveryCase:
    """Reads every case listed for a question usable (core.query.relevant_cases), no model
    asked: what the search and the checks pass, as this script measures them."""

    def converse(self, **request: Any) -> dict[str, Any]:
        from core.query.relevant_cases import TOOL

        listed = json.loads(request["messages"][0]["content"][0]["text"])["cases"]
        said = [{"id": c["id"], "why": "", "verdict": "usable"} for c in listed]
        use = {"toolUse": {"name": TOOL, "input": {"cases": said}}}
        return {"output": {"message": {"content": [use]}}, "usage": {}}


def run(
    project: str,
    translated: Callable[..., Any] | None,
    index: Any,
) -> dict[str, Any]:
    """The three cases kept, prepared and put for `project`, then asked."""
    from application.questions.answer_scope import relations
    from application.questions.verified_examples import (
        Asker,
        VerifiedExamples,
        kept_case,
        prepare_case,
    )
    from application.questions.verified_store import InMemoryVerifiedRepository

    snapshot = knowledge(project)
    cases = InMemoryVerifiedRepository()
    by_case: dict[str, str] = {}
    prepared: dict[str, Any] = {}
    for number, (lang, text, spec) in enumerate(CASES, start=1):
        question = confirmed(snapshot, number, text, spec)
        case: VerifiedQuery = kept_case(question, "scratch", WHEN, snapshot, relations(snapshot))
        if case.spec is None:
            sys.exit(f"case {number} kept no spec")
        cases.create(case)
        by_case[case.id] = lang
        done = prepare_case(cases, index, project, case.id, snapshot, LANGUAGES, translated)
        ready = cases.get(project, case.id)
        assert ready is not None
        prepared[lang] = {
            "done": done,
            "texts": {k: v.model_dump() for k, v in sorted(ready.texts.items())},
        }
        print(project, lang, json.dumps(done, ensure_ascii=False), file=sys.stderr)
    keys = [k for c in cases.list(project) for k in c.indexed]
    waited = visible(index, project, keys)
    asker = Asker(EVERYTHING, relations(snapshot))
    examples = VerifiedExamples(cases, index)
    pairs = [
        {
            "case": case_lang,
            "asked_in": q_lang,
            **asked(index, examples, asker, snapshot, project, q, case_lang, by_case),
        }
        for case_lang, questions in ASKED.items()
        for q_lang, q in questions.items()
    ]
    unrelated = [
        {"asked_in": q_lang, **asked(index, examples, asker, snapshot, project, q, None, by_case)}
        for q_lang, q in UNRELATED.items()
    ]
    return {
        "project": project,
        "records": len(keys),
        "visible_s": waited,
        "prepared": prepared,
        "pairs": pairs,
        "unrelated": unrelated,
    }


def table(result: dict[str, Any]) -> str:
    """Rows: the question's language; columns: the case's. A cell: the right case's rank
    among those found, shown or not, its word rank and its cosine (the nearest other's)."""
    lines = [
        "| question \\ case | " + " | ".join(f"{c} case" for c in LANGUAGES) + " |",
        "|---|" + "---|" * len(LANGUAGES),
    ]
    by = {(p["asked_in"], p["case"]): p for p in result["pairs"]}
    for q in LANGUAGES:
        cells = []
        for c in LANGUAGES:
            p = by[(q, c)]
            shown = "shown" if p["shown"] and p["shown"][0] == c else f"shown {p['shown']}"
            cells.append(
                f"rank {p['rank']}, {shown}, words #{p['words_rank']}, "
                f"cos {p['cosine']} ({p['nearest_other_cosine']})"
            )
        lines.append(f"| {q} question | " + " | ".join(cells) + " |")
    for u in result["unrelated"]:
        lines.append(
            f"| {u['asked_in']} unrelated | found {u['found']} | shown {u['shown']} | "
            f"cos of nearest {u['nearest_other_cosine']} |"
        )
    return "\n".join(lines)


def main(argv: list[str]) -> None:
    account, scratch, out = argv
    from model_account import as_profile

    if as_profile() != account:
        sys.exit(f"the profile does not answer as {account}: nothing written")
    from knoria_ops import deployed_settings

    from adapters.models.document_embeddings import DocumentEmbeddings
    from adapters.models.translation import translate_with_bedrock
    from adapters.persistence.search_backends import backend, search_index
    from application.questions.verified_examples import ExampleIndex

    settings = deployed_settings()
    if backend(settings) != "s3vectors":
        sys.exit(f"the install searches {backend(settings) or 'no index'}, not S3 Vectors")
    records = search_index(settings, put=True, search=True, visible=True)
    assert records is not None
    embed = DocumentEmbeddings(
        settings.document_embedding_model, settings.document_embedding_region, interactive=True
    )
    index = ExampleIndex(records, embed)
    print(
        "embeddings", settings.document_embedding_model, "translator", settings.llm_model_id,
        file=sys.stderr,
    )  # fmt: skip
    translated = run(scratch, translate_with_bedrock(settings.llm_model_id), index)
    alone = run(f"{scratch}-mono", None, index)
    report = {
        "account": account,
        "embeddings": settings.document_embedding_model,
        "translator": settings.llm_model_id,
        "translated": translated,
        "untranslated": alone,
    }
    Path(out).write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    print("## With each case's words in every language\n\n" + table(translated))
    print("\n## Each case in its own language alone\n\n" + table(alone))


if __name__ == "__main__":
    main(sys.argv[1:])
