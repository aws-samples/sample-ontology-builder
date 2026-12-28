"""An answer the review doubts is read once more with what the project's documents state of the
question, as its writer was given it (query/review.py): a limit a document sets is asked, not
one the SQL adds; a doubt no statement settles stands. Synthetic."""

import json
from datetime import date

import pytest
from test_found_none import AVERAGE, COUNTED, JOINED, NO, ORDERS, QUESTION, SNAPSHOT, UNSAID, YES
from test_found_none import Model as Verdicts

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.path import Path, PathAnswer
from core.query.read import answer_read
from core.query.review import review, system
from core.query.spec import Measure, QuerySpec

RULE = {
    "document": "Order desk",
    "kind": "rule",
    "about": "Large orders",
    "says": "An order of 500 or less is not a large one.",
}
ADDED = {
    "answers": False,
    "kind": "condition_extra",
    "problem": "The SQL keeps orders above 500 alone.",
    "column": "shop.orders.amount",
}
MISSING = {
    "answers": False,
    "kind": "condition_missing",
    "problem": "No city is held.",
    "stated": "in Busan",
}


def given(*rules):
    known = SNAPSHOT.model_copy(deep=True)
    known._document_rules = list(rules)
    return known


def sent(request) -> dict:
    return json.loads(request["messages"][0]["content"][0]["text"])


def read(model, *, documents=(), **extra):
    return review(
        "How many large orders?", {"measures": []}, "SELECT 1 AS n", [], ["n"], [["1"]],
        client=model, model_id="m", documents=documents, **extra,
    )  # fmt: skip


def test_a_doubt_is_read_again_with_what_the_documents_state():
    model = Verdicts(UNSAID, ADDED, YES)
    found, tokens = read(model, documents=[RULE])
    assert found.answers and (tokens["input"], tokens["output"]) == (2, 2)
    first, again = model.reviewed
    # The first reading is asked as it always was: nothing of the documents, nor of a doubt.
    assert first["system"][0]["text"] == system()
    assert {"document_rules", "doubt"}.isdisjoint(sent(first))
    # The second holds all the first did, the statements and what it found wrong.
    assert again["system"][0]["text"].startswith(system() + "\n")
    assert "document_rules" in again["system"][0]["text"].removeprefix(system())
    assert sent(again) == sent(first) | {
        "document_rules": [RULE],
        "doubt": {k: v for k, v in ADDED.items() if k != "answers"},
    }


def test_a_doubt_the_documents_do_not_settle_stands_as_read_with_them():
    found, _ = read(Verdicts(UNSAID, ADDED, MISSING), documents=[RULE])
    assert (found.answers, found.kind, found.stated) == (False, "condition_missing", "in Busan")


@pytest.mark.parametrize(("verdict", "documents"), [(ADDED, ()), (YES, [RULE])])
def test_with_no_statement_or_no_doubt_nothing_more_is_read(verdict, documents):
    model = Verdicts(UNSAID, verdict)
    found, tokens = read(model, documents=documents)
    assert found.answers is verdict["answers"] and len(model.reviewed) == 1
    assert (tokens["input"], tokens["output"]) == (1, 1)


@pytest.mark.parametrize("failure", ["raised", "unreadable"])
def test_a_second_reading_that_fails_leaves_the_doubt(failure):
    class Failing(Verdicts):
        def converse(self, **request):
            if len(self.reviewed) == 1 and failure == "raised":
                raise TimeoutError
            return super().converse(**request)

    model = Failing(UNSAID, ADDED, {"answers": "neither"})
    found, tokens = read(model, documents=[RULE])
    assert (found.answers, found.kind) == (False, "condition_extra")
    assert tokens["input"] == (1 if failure == "raised" else 2)
    # The first reading failing lets the answer be, as before.
    assert read(Verdicts(UNSAID, {"answers": "neither"}), documents=[RULE])[0].answers


def asked(model, known, later):
    return answer(
        QUESTION, known, client=model, model_id="m",
        run_sql=lambda *_: QueryResult(["store", "orders"], [["1", "3"]], 0),
        today=date(2026, 4, 1), later=[Path("direct", lambda *_: later)], check=True,
    )  # fmt: skip


def direct(sql, rows, columns=("store_id",)):
    return PathAnswer(
        status="answered",
        sql=sql,
        columns=list(columns),
        rows=[list(r) for r in rows],
        read=answer_read(SNAPSHOT, sql, None),
    )


def test_a_limit_a_document_sets_is_no_doubt_of_the_queryspec_s_answer():
    model = Verdicts(COUNTED, ADDED, YES)
    found = asked(model, given(RULE), direct(JOINED, [["9"]]))
    assert (found.status, found.engine) == ("answered", "queryspec")
    # The same answer read again, not the question written again.
    first, again = model.reviewed
    assert found.fallthrough == [] and sent(again) == sent(first) | {
        "document_rules": [RULE],
        "doubt": {k: v for k, v in ADDED.items() if k != "answers"},
    }
    # Without the statements the doubt has it written again, and passes the question on.
    model = Verdicts(COUNTED, ADDED, ADDED, YES)
    found = asked(model, given(), direct(JOINED, [["9"]]))
    assert (found.status, found.engine) == ("answered", "direct")
    assert [f.kind for f in found.fallthrough] == ["doubted"]


def test_nor_of_a_later_path_s():
    model = Verdicts(UNSAID, MISSING, YES)
    found = asked(model, given(RULE), direct(JOINED, [["9"]]))
    assert (found.status, found.engine, found.rows) == ("answered", "direct", [["9"]])
    assert [f.engine for f in found.fallthrough] == ["queryspec"] and len(model.reviewed) == 2
    # Without them its answer is refused for the doubt.
    found = asked(Verdicts(UNSAID, MISSING), given(), direct(JOINED, [["9"]]))
    assert found.status == "not_answerable" and found.refusal is not None
    assert found.refusal.code == "review.condition_missing"


@pytest.mark.parametrize(
    "empty", [direct(JOINED, []), direct(AVERAGE, [[None]], columns=["average"])]
)
def test_nothing_found_is_confirmed_by_what_a_document_states(empty):
    model = Verdicts(UNSAID, NO, YES)
    found = asked(model, given(RULE), empty)
    assert (found.status, found.engine) == ("answered", "direct"), found.message
    _, again = model.reviewed
    assert "found nothing" in again["system"][0]["text"]
    assert sent(again)["document_rules"] == [RULE]
    # Not confirmed with them either: said so, never as none.
    found = asked(Verdicts(UNSAID, NO, NO), given(RULE), empty)
    assert found.status == "not_answerable" and found.refusal is not None


def test_the_review_reads_the_sql_with_the_numbers_as_they_were_asked():
    """A plan compares a number worked out in doubles at its digits (exact_numbers.told)."""
    spent = Measure(table=ORDERS, column="amount", aggregation="sum", label="orders")
    past = [{"measure": 0, "op": ">", "value": 500.5}]
    large = QuerySpec.model_validate(
        COUNTED.model_dump() | {"measures": [spent.model_dump()], "compare": past, "filters": []}
    )
    model = Verdicts(large, YES)
    found = asked(model, given(), direct(JOINED, [["9"]]))
    assert (found.status, found.engine) == ("answered", "queryspec")
    [read_] = model.reviewed
    said = sent(read_)["sql"]
    assert "E-13" in found.sql and "> 500.5" in said and "E-13" not in said
