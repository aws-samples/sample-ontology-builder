"""Where each piece of knowledge went on a question's way to its answer (knowledge_path.py),
read back from the traces core.query.knowledge_use writes."""

from datetime import UTC, datetime

from application.questions.knowledge_path import knowledge_path
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TermKnowledge
from core.query.knowledge_use import FOUND, GIVEN, USED, key, said_now

METRICS = [
    MetricKnowledge(
        id=f"shop.orders.{name}",
        name=name,
        label=name,
        table="shop.orders",
        aggregation="sum",
        target_column=name,
        time_column=None,
    )
    for name in ("amount", "fee", "tax")
]
TERM = TermKnowledge(
    term="큰 주문",
    meaning="금액이 70 이상인 주문",
    source="edit",
    added_by="u",
    added_at=datetime(2026, 1, 1, tzinfo=UTC),
)
SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=8,
    created_at=datetime(2026, 1, 1, tzinfo=UTC),
    tables=[],
    joins=[],
    metrics=METRICS,
    concepts=[],
    code_domains=[],
    analysis_runs=[],
    terms=[TERM],
)
AMOUNT, FEE, TAX = (key("metric", m.id) for m in METRICS)
BIG = key("term", TERM.term)
NOW = said_now(SNAPSHOT)


def found(named=(), searched=(), at=1):
    said = {"named": list(named), "searched": list(searched), "tables": 1, "version": 8}
    return {"kind": FOUND, "start_ms": at, **said}


def given(path, items, at=2, linked=True):
    of = dict(items) if isinstance(items, dict) else {i: NOW[i] for i in items}
    sizes = {"metrics": len(of), "terms": 0, "tables": 1, "dropped": []}
    said = {"kind": GIVEN, "start_ms": at, "path": path, "linked": linked, "items": of}
    return {**said, "version": 8, **sizes}


def used(path, at=3, **said):
    of = {"named": [], "computed": [], "held": [], "unheld": {}, **said}
    return {"kind": USED, "start_ms": at, "path": path, "version": 8, **of}


def read(*spans, question="q"):
    [one] = knowledge_path([{"question_id": question, "spans": list(spans)}], SNAPSHOT)
    return one, {i.name: i for i in one.items}


def test_an_item_is_followed_by_name_from_the_search_to_the_sql():
    one, items = read(
        {"kind": "search.knowledge", "start_ms": 0, "indexed": 7, "version": 8, "unseen": True},
        found(named=[AMOUNT], searched=[FEE, TAX]),
        given("queryspec", [AMOUNT, FEE]),
        given("direct", [AMOUNT, FEE]),
        used("direct", computed=[AMOUNT]),
    )
    assert (one.version, one.indexed, one.unseen, one.answered_by) == (8, 7, True, "direct")
    amount, fee, tax = (items[f"shop.orders.{n}"] for n in ("amount", "fee", "tax"))
    assert (amount.found, amount.given, amount.used) == (
        "named",
        ["queryspec", "direct"],
        ["computed"],
    )
    assert amount.lost == ""
    # Shown and passed by; found and shown by no prompt: two different defects.
    assert (fee.lost, tax.lost) == ("writer", "prompt")
    assert tax.given == []


def test_a_definition_the_sql_does_not_hold_to_is_lost_in_the_calculation():
    _, items = read(given("direct", [BIG]), used("direct", unheld={BIG: ["number"]}))
    big = items["큰 주문"]
    assert (big.used, big.why, big.lost) == (["unheld"], ["number"], "calculation")


def test_a_definition_shown_as_it_was_before_it_changed():
    _, now = read(given("direct", [BIG]), used("direct", held=[BIG]))
    _, then = read(given("direct", {BIG: "0" * 8}), used("direct", held=[BIG]))
    assert (now["큰 주문"].changed, then["큰 주문"].changed) == (False, True)


def test_a_whole_catalog_shows_every_item():
    one, items = read(given("queryspec", [], linked=False), used("queryspec", named=[AMOUNT]))
    assert items["shop.orders.amount"].given == ["queryspec"]
    assert [p.linked for p in one.prompts] == [False]


def test_the_answer_kept_is_the_last_one():
    _, items = read(
        given("queryspec", [AMOUNT, FEE]),
        used("queryspec", at=3, computed=[FEE]),
        given("direct", [AMOUNT, FEE], at=4),
        used("direct", at=5, computed=[AMOUNT]),
    )
    assert items["shop.orders.amount"].used == ["computed"]
    assert "shop.orders.fee" not in items  # found by nothing, used by no answer kept


def test_nothing_answered_loses_nothing_by_itself():
    one, items = read(found(named=[AMOUNT]), given("queryspec", []))
    assert one.answered_by == "" and items["shop.orders.amount"].lost == ""


def test_questions_are_told_apart_and_a_trace_without_the_records_is_none():
    traces = [
        {"question_id": "b", "started_at": "2", "spans": [given("direct", [FEE])]},
        {"question_id": "a", "started_at": "1", "spans": [used("direct", computed=[AMOUNT])]},
        {"question_id": "c", "started_at": "3", "spans": [{"kind": "model", "start_ms": 0}]},
    ]
    assert [q.question_id for q in knowledge_path(traces, SNAPSHOT)] == ["a", "b"]
    # Named by no knowledge: the key stands for the item.
    [a, _] = knowledge_path(traces)
    assert [(i.name, i.key, i.changed) for i in a.items] == [("", AMOUNT, None)]
