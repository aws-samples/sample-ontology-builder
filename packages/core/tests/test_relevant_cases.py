"""Which confirmed cases found for a question it can use (core.query.relevant_cases): one
model request lists each case beside the question and the definitions it has in hand,
each with what it computes and the code's evidence of its metrics; a case's verdict is
what one call of its tool says of its id, and any other answer is none. Fake models
answer by the tool asked; synthetic tables and words only."""

import json
import logging
from datetime import UTC, datetime

import pytest
from test_query_semantics import column, snapshot, table

from core.bedrock import SHORT_ANSWER_TOKENS
from core.knowledge.definition_structure import DefinedCondition, StructuredDefinition
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import MetricKnowledge, TermKnowledge
from core.query import relevant_cases
from core.query.relevant_cases import (
    MOST_IN_HAND,
    TOOL,
    VERDICTS,
    Candidate,
    in_hand,
    metric_said,
    named_metrics,
    read_relevant,
    request,
    verdicts,
)

WHEN = datetime(2026, 12, 10, tzinfo=UTC)
ORDERS = table(
    "shop.orders",
    [
        column("order_id", "string", "identifier"),
        column("amount", "double", "measure"),
        column("balance", "double", "measure"),
        column("status", "string", "attribute"),
    ],
)
REVENUE = MetricKnowledge(
    id="shop.orders.revenue",
    name="revenue",
    label="Order Revenue",
    synonyms=["Takings"],
    description="What the paid orders came to.",
    table="shop.orders",
    aggregation="sum",
    target_column="amount",
    filters=[{"column": "status", "op": "=", "value": "paid"}],
    time_column=None,
    time_semantics="event",
)
BALANCE = MetricKnowledge(
    id="shop.orders.balance",
    name="balance",
    label="Open Balance",
    table="shop.orders",
    aggregation="max",
    target_column="balance",
    time_column=None,
    time_semantics="state",
)
BROKEN = REVENUE.model_copy(
    update={"id": "shop.orders.old", "label": "Stale Figure", "synonyms": [], "status": "invalid"}
)
SHOP = snapshot([ORDERS], metrics=[REVENUE, BALANCE, BROKEN])

SPEC = {"measures": [{"metric": REVENUE.id, "label": "Order Revenue"}]}
MONTHLY = Candidate(
    question="Order revenue in October 2026",
    computes="Order Revenue; 2026-10-01~2026-10-31",
    spec=SPEC,
    sql="",
    metrics={REVENUE.id: metric_said(REVENUE)},
    definitions=[{"word": "Paid Order", "meaning": "An order paid in full.", "source": "document"}],
    found=None,
    named=[REVENUE.id],
)
COUNTED = Candidate(
    question="How many orders were placed?",
    computes="",
    spec=None,
    sql='SELECT count(*) FROM "shop"."orders"',
    metrics={},
    found=[],
)


def test_the_request_lists_each_case_beside_the_question_and_what_it_holds_and_forces_its_tool():
    held = [{"word": "Paid Order", "meaning": "An order paid in full.", "source": "document"}]
    sent = request("Order revenue in November 2026", held, [MONTHLY, COUNTED], "m")
    task, rule, cache = sent["system"]
    assert TOOL in task["text"] and "unclear" in task["text"]
    assert rule["text"].startswith("Everything you are given")  # core.untrusted
    assert cache == {"cachePoint": {"type": "default"}}
    [message] = sent["messages"]
    asked = json.loads(message["content"][0]["text"])
    assert asked == {
        "question": "Order revenue in November 2026",
        "in_hand": held,
        "cases": [MONTHLY.payload(0), COUNTED.payload(1)],
    }
    first, second = asked["cases"]
    assert (first["id"], second["id"]) == ("C0", "C1")
    assert first["spec"] == SPEC and "sql" not in first
    assert second["sql"] == COUNTED.sql and "spec" not in second and second["metrics"] == {}
    # The code's evidence: no knowledge search ran (null), or it found none of its metrics.
    assert first["metric_evidence"] == {"found": None, "named": [REVENUE.id]}
    assert second["metric_evidence"] == {"found": [], "named": []}
    assert sent["toolConfig"]["toolChoice"] == {"tool": {"name": TOOL}}
    [tool] = sent["toolConfig"]["tools"]
    item = tool["toolSpec"]["inputSchema"]["json"]["properties"]["cases"]["items"]
    assert item["properties"]["verdict"]["enum"] == list(VERDICTS)
    assert set(item["required"]) == {"id", "why", "verdict"}
    assert sent["inferenceConfig"] == {"maxTokens": SHORT_ANSWER_TOKENS}
    assert MONTHLY.size() == len(json.dumps(MONTHLY.payload(0), ensure_ascii=False))


def test_a_metric_is_listed_as_the_knowledge_computes_it_now():
    """Its aggregation, its conditions and what its number is in time: a sum of events
    over a period is no balance read at a moment."""
    assert metric_said(REVENUE) == {
        "label": "Order Revenue",
        "computes": "sum(amount)",
        "table": "shop.orders",
        "where": ["status = paid"],
        "in_time": "event",
        "description": "What the paid orders came to.",
    }
    assert metric_said(BALANCE) == {
        "label": "Open Balance",
        "computes": "max(balance)",
        "table": "shop.orders",
        "in_time": "state",
    }
    ratio = REVENUE.model_copy(
        update={"divide_by": BALANCE.id, "filters": [], "time_semantics": "unknown"}
    )
    said = metric_said(ratio)
    assert said["divided_by"] == BALANCE.id and "in_time" not in said and "where" not in said


def _reply(*blocks):
    return {"output": {"message": {"content": list(blocks)}}}


def _use(given, name=TOOL):
    return {"toolUse": {"name": name, "input": given}}


def _cases(*said):
    return _reply(_use({"cases": list(said)}))


def _one(id_, verdict, why="why"):
    return {"id": id_, "why": why, "verdict": verdict}


@pytest.mark.parametrize(
    ("response", "found"),
    [
        (_cases(_one("C0", "usable"), _one("C1", "unrelated")), ("usable", "unrelated")),
        (_cases(_one("C1", "conflicts"), _one("C0", "unclear")), ("unclear", "conflicts")),
        # A case it says nothing of has no verdict.
        (_cases(_one("C0", "usable")), ("usable", None)),
        # The same verdict twice is one; two different ones are none.
        (_cases(_one("C0", "usable"), _one("C0", "usable")), ("usable", None)),
        (_cases(_one("C0", "usable"), _one("C0", "unrelated")), (None, None)),
        # No id of this list, no verdict of the four: nothing said of any case.
        (_cases(_one("C2", "usable"), _one("C01", "usable"), _one("D0", "usable")), (None, None)),
        (_cases({"id": 0, "why": "", "verdict": "usable"}), (None, None)),
        (_cases(_one("C0", "maybe"), _one("C1", "Usable")), (None, None)),
        (_cases("C0 usable"), (None, None)),
        (_reply(_use({"cases": "C0"})), (None, None)),
        (_reply(_use(["C0"])), (None, None)),
        # Another tool, two calls, words alone, nothing.
        (_reply(_use({"cases": [_one("C0", "usable")]}, name="record_query")), (None, None)),
        (_reply(_use({"cases": [_one("C0", "usable")]}), _use({"cases": []})), (None, None)),
        (_reply({"text": "C0 is usable"}), (None, None)),
        ({}, (None, None)),
    ],
)
def test_each_case_s_verdict_is_what_one_call_of_its_tool_says_of_its_id(response, found):
    assert verdicts(response, 2)[0] == found


def test_a_reason_is_kept_short_and_one_that_is_no_text_is_none():
    given = _cases(_one("C0", "usable", "x" * 500), {"id": "C1", "verdict": "unrelated", "why": 3})
    said, why = verdicts(given, 2)
    assert said == ("usable", "unrelated")
    assert len(why[0]) == 160 and why[0].endswith("…") and why[1] == ""


class Model:
    """A fake model answering the reading with `given` (its tool's input); `fails`, it
    raises. Every request kept."""

    def __init__(self, given=None, fails=False):
        self.given, self.fails = given, fails
        self.calls: list[dict] = []

    def converse(self, **request):
        self.calls.append(request)
        if self.fails:
            raise RuntimeError("model down")
        return {
            **_reply(_use(self.given)),
            "usage": {"inputTokens": 700, "cacheReadInputTokens": 50, "outputTokens": 9},
            "stopReason": "tool_use",
        }


def test_one_request_reads_them_all_and_its_log_holds_its_counts_alone(caplog):
    model = Model(
        {
            "cases": [
                _one("C0", "usable", "the same revenue for another month"),
                _one("C1", "unrelated", "a count of orders, not what they came to"),
            ]
        }
    )
    with caplog.at_level(logging.INFO, logger=relevant_cases.__name__):
        read = read_relevant(model, "m", "Order revenue in November 2026", [], [MONTHLY, COUNTED])
    assert read.verdicts == ("usable", "unrelated")
    assert read.why == (
        "the same revenue for another month",
        "a count of orders, not what they came to",
    )
    assert read.tokens == {"input": 700, "cached": 50, "written": 0, "output": 9}
    assert len(model.calls) == 1
    assert 'relevant.read listed=2 {"usable": 1, "unrelated": 1}' in caplog.text
    # The model's words, the question's and the cases' are never logged.
    assert "another month" not in caplog.text and "November" not in caplog.text
    # Failing, it raises to its caller, who shows no case (verified_examples).
    with pytest.raises(RuntimeError):
        read_relevant(Model(fails=True), "m", "Order revenue", [], [MONTHLY])


def _term(word, meaning, source="approved", **extra):
    return TermKnowledge(
        term=word, meaning=meaning, source=source, added_by="u", added_at=WHEN, **extra
    )


def test_in_hand_are_the_conversation_s_the_documents_and_the_knowledge_s_words_it_says():
    mine = _term("Big Basket", "An order of 100 or more.", source="conversation:c1")
    said = _term("Takings Day", "A day with paid orders.", synonyms=["Payday"])
    unsaid = _term("Quiet Week", "A week with no order.")
    late = DocumentDefinition(
        word="Late Order",
        meaning="An order not yet paid.",
        document_id="hb",
        document_name="shop-handbook.pdf",
        usable=True,
        structure=StructuredDefinition(
            mapped=True,
            table="shop.orders",
            aggregation="count",
            conditions=[
                DefinedCondition(table="shop.orders", column="status", op="!=", value="paid")
            ],
        ).model_dump(mode="json"),
    )
    shop = SHOP.model_copy(update={"terms": [mine, said, unsaid]})
    shop._document_definitions = [late]
    found = in_hand(shop, "How many late orders were placed on each payday?")
    assert [(d["word"], d["source"]) for d in found] == [
        ("Big Basket", "conversation"),
        ("Late Order", "document"),
        ("Takings Day", "knowledge"),
    ]
    assert found[0]["meaning"] == "An order of 100 or more."
    assert "An order not yet paid." in found[1]["meaning"]
    # Each word once, at most so many, each meaning cut.
    many = [_term(f"Word {i}", "m " * 400, source=f"conversation:c{i}") for i in range(20)]
    crowded = SHOP.model_copy(update={"terms": [*many, many[0]]})
    listed = in_hand(crowded, "Order revenue")
    assert len(listed) == MOST_IN_HAND and len({d["word"] for d in listed}) == MOST_IN_HAND
    assert all(len(d["meaning"]) <= 300 for d in listed)


def test_named_metrics_are_the_valid_ones_whose_name_the_question_says_as_a_word():
    assert named_metrics(SHOP, "Order revenue in November") == {REVENUE.id}
    assert named_metrics(SHOP, "Takings by status") == {REVENUE.id}
    assert named_metrics(SHOP, "What did the paid orders come to?") == frozenset()
    assert named_metrics(SHOP, "Open balance and order revenue") == {REVENUE.id, BALANCE.id}
    # An invalid metric is named by none of its names.
    assert named_metrics(SHOP, "Stale figure by status") == frozenset()
