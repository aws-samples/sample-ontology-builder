"""The SQL path's answer that found nothing (answer._none_met): there is none of what was
asked, where the review confirms its conditions are the question's, however many tables it
joins; else said to be unconfirmed, never as a question that could not be computed."""

from datetime import date

import pytest
from test_query_semantics import column, join, snapshot, table

from core.analysis.athena import QueryResult
from core.query.answer import UNRESOLVED_EMPTY, _none_met, answer
from core.query.path import Path, PathAnswer
from core.query.read import answer_read
from core.query.spec import Condition, Dimension, Measure, QuerySpec

ORDERS, STORES = "shop.orders", "shop.stores"
SNAPSHOT = snapshot(
    [
        table(
            ORDERS,
            [
                column("order_id", "bigint", "identifier"),
                column("store_id", "bigint", "identifier"),
                column("amount", "double", "measure"),
            ],
            key_columns=["order_id"],
            key_verified=True,
        ),
        table(
            STORES,
            [column("store_id", "bigint", "identifier"), column("city", "varchar", "code")],
            role="dimension",
            key_columns=["store_id"],
            key_verified=True,
        ),
    ],
    [join(ORDERS, STORES, ("store_id", "store_id"))],
)
QUESTION = "Which stores in Busan took an order above 500?"
JOINED = (
    "SELECT DISTINCT s.store_id FROM shop.stores AS s JOIN shop.orders AS o "
    "ON o.store_id = s.store_id WHERE s.city = 'Busan' AND o.amount > 500"
)
AVERAGE = (
    "SELECT AVG(o.amount) AS average FROM shop.orders AS o JOIN shop.stores AS s "
    "ON o.store_id = s.store_id WHERE s.city = 'Busan'"
)
UNSAID = QuerySpec(answerable=False, unsupported="other", reason="not said here")
COUNTED = QuerySpec(
    answerable=True,
    measures=[Measure(table=ORDERS, aggregation="count", label="orders")],
    dimensions=[Dimension(table=ORDERS, column="store_id", label="store")],
    filters=[Condition(table=ORDERS, column="amount", op=">", value="500")],
)
YES = {"answers": True}
NO = {"answers": False, "problem": "The question names no city.", "kind": "condition_extra"}


class Model:
    """Writes the spec it is given, and gives each review asked of it in turn."""

    def __init__(self, spec, *verdicts):
        self.spec, self.verdicts, self.reviewed = spec, list(verdicts), []

    def converse(self, **request):
        name = request["toolConfig"]["tools"][0]["toolSpec"]["name"]
        given = self.spec.model_dump(mode="json")
        if name == "record_review":
            self.reviewed.append(request)
            given = self.verdicts.pop(0)
        return {
            "stopReason": "tool_use",
            "output": {"message": {"content": [{"toolUse": {"name": name, "input": given}}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


def asked(model, sql, rows=(), columns=("store_id",), spec_rows=()):
    direct = PathAnswer(
        status="answered",
        sql=sql,
        columns=list(columns),
        rows=[list(r) for r in rows],
        read=answer_read(SNAPSHOT, sql, None),
    )
    return answer(
        QUESTION, SNAPSHOT, client=model, model_id="m",
        run_sql=lambda *_: QueryResult(["store", "orders"], [list(r) for r in spec_rows], 0),
        today=date(2026, 4, 1), later=[Path("direct", lambda *_: direct)], check=True,
    )  # fmt: skip


def test_none_of_what_was_asked_is_the_answer_where_its_conditions_are_the_question_s():
    model = Model(UNSAID, YES)
    given = asked(model, JOINED)
    assert (given.status, given.engine, given.rows) == ("answered", "direct", []), given.message
    assert given.sql == JOINED and [f.engine for f in given.fallthrough] == ["queryspec"]
    [request] = model.reviewed
    assert "found nothing" in request["system"][0]["text"]


def test_an_average_of_no_rows_is_confirmed_as_one():
    given = asked(Model(UNSAID, YES), AVERAGE, rows=[[None]], columns=["average"])
    assert (given.status, given.rows) == ("answered", [[None]]), given.message


@pytest.mark.parametrize(("sql", "rows"), [(JOINED, []), (AVERAGE, [[None]])])
def test_where_it_cannot_be_confirmed_that_is_said_and_no_value_is_shown(sql, rows):
    given = asked(Model(UNSAID, NO), sql, rows=rows)
    assert given.status == "not_answerable" and given.refusal is not None
    assert given.refusal.code == UNRESOLVED_EMPTY
    assert "names no city" in given.message
    assert given.sql == sql and given.rows == []
    assert [(f.engine, f.kind) for f in given.fallthrough] == [
        ("queryspec", "shape"),
        ("direct", "doubted"),
    ]


def test_a_review_that_says_nothing_leaves_the_first_refusal_as_it_was():
    given = asked(Model(UNSAID, {"answers": False}), JOINED)
    assert given.status == "not_answerable" and given.refusal is None
    assert [(f.engine, f.kind) for f in given.fallthrough][-1] == ("direct", "empty")


@pytest.mark.parametrize(
    "sql",
    [
        # A join the catalog does not hold may be why nothing matched, and no review can tell.
        JOINED.replace("o.store_id = s.store_id", "o.order_id = s.store_id"),
        # No condition of its own: nothing it asks of its rows can have left them out.
        "SELECT s.store_id FROM shop.stores AS s JOIN shop.orders AS o ON o.store_id = s.store_id",
    ],
    ids=["an unknown join", "no condition"],
)
def test_what_else_can_be_why_nothing_was_found_is_not_asked_about(sql):
    model = Model(UNSAID)
    given = asked(model, sql)
    assert given.status == "not_answerable" and model.reviewed == []


@pytest.mark.parametrize(
    ("rows", "none"),
    [
        ([], True),
        ([[None, None]], True),
        ([["7", None]], False),  # a store that is there, its figure empty
        ([[None], [None]], False),  # two rows were found
    ],
)
def test_nothing_was_found_where_no_row_or_no_value_at_all_came_back(rows, none):
    read = answer_read(SNAPSHOT, JOINED, None)
    found = PathAnswer(status="answered", sql=JOINED, columns=["a", "b"], rows=rows, read=read)
    assert _none_met(found) is none


def test_a_condition_on_a_groups_figure_counts_as_one():
    grouped = (
        "SELECT o.store_id FROM shop.orders AS o GROUP BY o.store_id HAVING SUM(o.amount) > 900"
    )
    assert asked(Model(UNSAID, YES), grouped).status == "answered"


def test_an_empty_answer_of_the_spec_its_review_doubts_gives_way_to_one_confirmed():
    """Two queries found nothing: the one whose conditions are confirmed is the answer."""
    doubts = {"answers": False, "problem": "It is counted by store too.", "kind": "breakdown"}
    model = Model(COUNTED, doubts, doubts, YES)
    given = asked(model, JOINED)
    assert (given.status, given.engine, given.rows) == ("answered", "direct", []), given.message


def test_an_empty_answer_of_the_spec_no_review_doubts_is_not_asked_about_again():
    model = Model(COUNTED, YES)
    given = asked(model, JOINED)
    assert (given.status, given.engine, given.rows) == ("answered", "queryspec", [])
    assert all("found nothing" not in r["system"][0]["text"] for r in model.reviewed)
