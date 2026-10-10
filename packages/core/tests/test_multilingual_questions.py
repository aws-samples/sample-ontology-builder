"""A question in Korean, English or Japanese meets the same metric and column, and compiles
to the same QuerySpec and SQL, on a synthetic project whose knowledge holds each item's
form in the three languages (knowledge/forms.py asked_in, at answer()).

The model is a stand-in that can only read what it is sent: it takes the metric and the
column whose label or synonyms the question's words name, from the CATALOG it is given.
What it could not be sent, it cannot find: the same questions over knowledge with no
forms find nothing in English or Japanese."""

import json
from datetime import UTC, date, datetime

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.edit import FormSet, recorded
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, MetricKnowledge, TableKnowledge
from core.query.answer import answer

AT = datetime(2026, 10, 1, tzinfo=UTC)
QUESTIONS = {
    "ko": "주문 채널별 매출 보여줘",
    "en": "show revenue by order channel",
    "ja": "注文チャネル別の売上を見せて",
}


def knowledge() -> KnowledgeSnapshot:
    orders = TableKnowledge(
        id="shop.orders",
        source_id="s",
        database="shop",
        name="orders",
        label="주문",
        role="event",
        key_columns=["order_id"],
        key_verified=True,
        columns=[
            ColumnKnowledge(name="order_id", type="bigint", role="identifier", label="주문 번호"),
            ColumnKnowledge(
                name="channel",
                type="string",
                role="dimension",
                label="주문 채널",
                values=["app", "web"],
            ),
            ColumnKnowledge(name="amount", type="double", role="measure", label="주문 금액"),
        ],
    )
    revenue = MetricKnowledge(
        id="shop.orders.revenue",
        name="revenue",
        label="매출",
        synonyms=["총매출"],
        table="shop.orders",
        aggregation="sum",
        target_column="amount",
        time_column=None,
    )
    return KnowledgeSnapshot(
        project_id="synthetic",
        version=3,
        created_at=AT,
        analysis_runs=[],
        tables=[orders],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[revenue],
    )


def worded() -> KnowledgeSnapshot:
    """The synthetic knowledge with its forms, as people (or the translation) wrote them."""
    return recorded(
        knowledge(),
        [
            FormSet(target="metric", id="shop.orders.revenue", lang="en", label="Revenue"),
            FormSet(target="metric", id="shop.orders.revenue", lang="ja", label="売上"),
            FormSet(target="column", id="shop.orders.channel", lang="en", label="Order channel"),
            FormSet(target="column", id="shop.orders.channel", lang="ja", label="注文チャネル"),
        ],
    )


class ReadingModel:
    """Answers with the metric and column the question names, as the catalog sent says them."""

    def __init__(self) -> None:
        self.catalogs: list[dict] = []

    def converse(self, **request):
        catalog = next(
            json.loads(b["text"].removeprefix("CATALOG "))
            for b in request["system"]
            if b.get("text", "").startswith("CATALOG ")
        )
        self.catalogs.append(catalog)
        asked = json.loads(request["messages"][-1]["content"][0]["text"])["question"].casefold()

        def named(entry: dict) -> bool:
            return any(w.casefold() in asked for w in [entry["label"], *entry.get("synonyms", [])])

        metrics = [m for m in catalog["metrics"] if named(m)]
        columns = [(t, c) for t in catalog["tables"] for c in t["columns"] if named(c)]
        spec = (
            {
                "answerable": True,
                "measures": [{"metric": metrics[0]["id"], "label": metrics[0]["label"]}],
                "dimensions": [
                    {"table": t["id"], "column": c["name"], "label": c["label"]} for t, c in columns
                ],
            }
            if metrics and columns
            else {"answerable": False, "reason": "no metric or column named"}
        )
        return {
            "output": {"message": {"content": [{"toolUse": {"input": spec}}]}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


def asked(snapshot: KnowledgeSnapshot, question: str) -> tuple[dict, list[str]]:
    ran: list[str] = []

    def run_sql(base_table: str, sql: str) -> QueryResult:
        ran.append(sql)
        return QueryResult(columns=["d0", "m0"], rows=[["app", "100"]], scanned_bytes=0)

    said = answer(
        question,
        snapshot,
        client=ReadingModel(),
        model_id="m",
        run_sql=run_sql,
        today=date(2026, 10, 1),
    )
    spec = said.spec.model_dump(mode="json", exclude={"reason"}) if said.spec else {}
    return spec, ran


def test_the_same_question_in_three_languages_compiles_to_the_same_spec_and_sql():
    snapshot = worded()
    found = {lang: asked(snapshot, question) for lang, question in QUESTIONS.items()}
    specs = {lang: spec for lang, (spec, _) in found.items()}
    assert specs["ko"]["measures"][0]["metric"] == "shop.orders.revenue"
    assert specs["ko"]["dimensions"][0]["column"] == "channel"
    assert specs["en"] == specs["ko"] and specs["ja"] == specs["ko"]
    sql = {lang: ran for lang, (_, ran) in found.items()}
    assert sql["ko"] and sql["en"] == sql["ko"] and sql["ja"] == sql["ko"]


@pytest.mark.parametrize("lang", ["en", "ja"])
def test_without_the_forms_the_other_languages_find_nothing(lang):
    spec, ran = asked(knowledge(), QUESTIONS[lang])
    assert not spec.get("measures") and ran == []


def test_a_question_is_sent_its_own_languages_forms_and_not_the_others():
    model = ReadingModel()
    answer(
        QUESTIONS["en"],
        worded(),
        client=model,
        model_id="m",
        run_sql=lambda *_: QueryResult(columns=[], rows=[], scanned_bytes=0),
        today=date(2026, 10, 1),
    )
    [metric] = model.catalogs[0]["metrics"]
    assert (metric["label"], metric["synonyms"]) == ("매출", ["총매출", "Revenue"])
    assert "売上" not in json.dumps(model.catalogs[0], ensure_ascii=False)
