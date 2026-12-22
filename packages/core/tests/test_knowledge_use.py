"""What a trace says of the knowledge on a question's way to its answer (knowledge_use.py):
what was found, what each writer's prompt showed and what the answer computes, each item by
a digest and never by its words."""

import json

import pytest
from test_explore import ORDERS, QUESTION, SNAPSHOT, TODAY, Engine, Writer, called, knowing

from core.analysis.interpret import Filter
from core.knowledge.model import MetricKnowledge, TermKnowledge
from core.query import knowledge_use, linking, told_parts
from core.query.direct import answer_directly
from core.query.execution_trace import Trace, tracing
from core.query.knowledge_use import GIVEN, USED, computed, key, said_now
from core.query.linking import Linked, linked
from core.query.seeds import Seeds
from core.query.told_parts import told_with


def metric(name, table=ORDERS, aggregation="sum", column="amount", **given):
    return MetricKnowledge(
        **{
            "id": f"{table}.{name}",
            "name": name,
            "label": name,
            "table": table,
            "aggregation": aggregation,
            "target_column": column,
            "time_column": None,
            **given,
        }
    )


TOTAL = metric("total")
BIG = metric("big", filters=[Filter(column="amount", op=">=", value="80")])
ROWS = metric("rows", aggregation="count", column=None)
SHARE = metric("share", divide_by=ROWS.id)
KNOWN = knowing(metrics=[TOTAL, BIG, ROWS, SHARE])


def term(word, meaning, **given):
    return TermKnowledge(
        **{
            "term": word,
            "meaning": meaning,
            "source": "conversation:c",
            "added_by": "u",
            "added_at": "2026-01-01T00:00:00Z",
            **given,
        }
    )


def records(trace, kind):
    return [s for s in trace.payload()["spans"] if s["kind"] == kind]


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT SUM(amount) AS t FROM shop.orders", {TOTAL.id}),
        # Through a CTE, and under a cast and a rounding.
        (
            "WITH o AS (SELECT order_no, amount FROM shop.orders) "
            "SELECT ROUND(CAST(SUM(o.amount) AS DOUBLE), 2) AS t FROM o",
            {TOTAL.id},
        ),
        # Another figure of the column, another column, another table: none of them.
        ("SELECT AVG(amount) AS t FROM shop.orders", set()),
        ("SELECT SUM(paid) AS t FROM shop.payments", set()),
        # A metric's own rows: kept by its condition, wherever it is written.
        ("SELECT SUM(amount) AS t FROM shop.orders WHERE amount >= 80", {TOTAL.id, BIG.id}),
        (
            "SELECT SUM(CASE WHEN amount >= 80 THEN amount END) AS t FROM shop.orders",
            {TOTAL.id, BIG.id},
        ),
        # ... by another cut-off it is not that metric.
        ("SELECT SUM(amount) AS t FROM shop.orders WHERE amount >= 90", {TOTAL.id}),
        # A ratio is computed with its denominator.
        ("SELECT SUM(amount) / COUNT(*) AS t FROM shop.orders", {TOTAL.id, ROWS.id, SHARE.id}),
        ("not SQL at all", set()),
    ],
)
def test_metrics_a_sql_computes(sql, expected):
    assert computed(KNOWN, sql) == expected | (
        {SHARE.id} if {TOTAL.id, ROWS.id} <= expected else set()
    )


def test_a_definition_changed_says_something_else():
    before = knowing(terms=[term("큰 주문", "금액이 50 이상인 주문")], metrics=[BIG])
    changed = BIG.model_copy(update={"filters": [Filter(column="amount", op=">=", value="70")]})
    after = knowing(terms=[term("큰 주문", "금액이 70 이상인 주문")], metrics=[changed])
    then, now = said_now(before), said_now(after)
    assert then.keys() == now.keys() == {key("term", "큰 주문"), key("metric", BIG.id)}
    assert all(then[k] != now[k] for k in then)
    # Its description or synonyms reworded, it computes what it did.
    reworded = BIG.model_copy(update={"description": "다른 설명", "synonyms": ["대형"]})
    assert (
        said_now(knowing(metrics=[reworded]))[key("metric", BIG.id)] == then[key("metric", BIG.id)]
    )


def test_what_a_prompt_showed_and_what_the_answer_computes():
    snapshot = knowing(metrics=[TOTAL, ROWS], terms=[term("큰 주문", "금액이 80 이상인 주문")])
    sql = "SELECT SUM(amount) AS total FROM shop.orders WHERE amount >= 80"
    writer = Writer([called("record_sql", sql=sql, answerable=True, reason="")])
    chosen = Linked(
        frozenset({ORDERS}), linking.tier0(snapshot), 8, question=QUESTION, seeds=Seeds()
    )
    with tracing(Trace({"question": "q"})) as trace:
        got = answer_directly(
            QUESTION,
            linked(snapshot, chosen),
            client=writer,
            model_id="m",
            run_sql=Engine(),
            today=TODAY,
        )
        knowledge_use.used("direct", snapshot, got.sql, None)
    [shown] = records(trace, GIVEN)
    assert shown["path"] == "direct" and shown["linked"]
    assert set(shown["items"]) == {key("metric", TOTAL.id), key("metric", ROWS.id)}
    [done] = records(trace, USED)
    assert done["computed"] == [key("metric", TOTAL.id)]
    # No word of the customer's is in the trace.
    said = json.dumps(trace.payload(), ensure_ascii=False)
    assert "주문" not in said and "amount" not in said


@pytest.mark.parametrize(("cut", "held"), [("80", True), ("50", False)])
def test_a_definition_in_hand_and_whether_the_sql_holds_to_it(cut, held):
    asked = [{"term": "큰 주문", "meaning": "금액이 80 이상인 주문"}]
    sql = f"SELECT COUNT(*) AS n FROM shop.orders WHERE amount >= {cut}"
    with tracing(Trace({"question": "q"})) as trace, told_with(asked, ["큰 주문은 몇 건?"]):
        knowledge_use.used("direct", SNAPSHOT, sql, None)
    [done] = records(trace, USED)
    word = key("term", "큰 주문")
    assert (done["held"], done["unheld"]) == (([word], {}) if held else ([], {word: ["number"]}))


@pytest.mark.parametrize(("cut", "held"), [("80", True), ("50", False)])
def test_an_approved_term_the_question_says_is_judged_as_a_definition_in_hand_is(cut, held):
    """Approved, it is no definition an answer is sent back for: told here all the same.
    One the question does not say is none of this answer's."""
    adopted = term(
        "큰 주문",
        "채택, 문서의 정의",
        source="document:guide",
        document_definition={
            "word": "큰 주문",
            "meaning": "금액이 80 이상인 주문",
            "document_id": "guide",
        },
    )
    snapshot = knowing(terms=[adopted, term("작은 주문", "금액이 10 이하인 주문")])
    sql = f"SELECT COUNT(*) AS n FROM shop.orders WHERE amount >= {cut}"
    with tracing(Trace({"question": "q"})) as trace, told_with([], ["큰 주문은 몇 건?"]):
        assert told_parts.unheld(told_parts.in_hand(snapshot), (), sql, snapshot) == []
        knowledge_use.used("direct", snapshot, sql, None)
    [done] = records(trace, USED)
    word = key("term", "큰 주문")
    assert (done["held"], done["unheld"]) == (([word], {}) if held else ([], {word: ["number"]}))


def test_the_words_found_and_the_version_they_are_of():
    snapshot = knowing(metrics=[TOTAL])
    with tracing(Trace({"question": "q"})) as trace:
        knowledge_use.found(
            snapshot, Seeds(terms=frozenset({"큰 주문"})), Seeds(metrics=frozenset({TOTAL.id})), 2
        )
    [found] = records(trace, knowledge_use.FOUND)
    assert found["named"] == [key("term", "큰 주문")]
    assert found["searched"] == [key("metric", TOTAL.id)]
    assert (found["version"], found["tables"]) == (7, 2)


def test_recording_never_costs_the_answer(monkeypatch, caplog):
    monkeypatch.setattr(knowledge_use, "computed", lambda *_: 1 / 0)
    knowledge_use.used("direct", SNAPSHOT, "SELECT 1", None)  # no trace: not even tried
    assert not caplog.records
    with tracing(Trace({"question": "q"})) as trace:
        knowledge_use.used("direct", SNAPSHOT, "SELECT SUM(amount) AS t FROM shop.orders", None)
    assert records(trace, USED) == []
    assert "knowledge_use.unrecorded step=used" in caplog.text
