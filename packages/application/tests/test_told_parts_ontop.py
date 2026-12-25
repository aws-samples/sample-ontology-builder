"""The Ontop path holds a definition in hand to the SQL Ontop made of its SPARQL, as the
SQL the model writes is held (core/query/told_parts.py): what it leaves out sends the
SPARQL back once, told what is missing, and the answer holding more of it is kept."""

import sys
import threading
from datetime import date
from pathlib import Path

import duckdb
import pytest

from application.questions.paths import sparql_path
from core.analysis.athena import QueryResult
from core.query.given_numbers import TOOL
from core.query.sparql import ANSWERED_AFTER
from core.query.told_parts import TOLD_UNHELD, told_with
from core.stopping import heeding

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_query_semantics import column, snapshot, table

DAY = date(2026, 10, 27)
SPARQL = "SELECT ?id WHERE { ?r <urn:test:id> ?id . ?r <urn:test:amount> ?v }"
LOOSE = "SELECT id FROM dw.orders"
HELD = "SELECT id FROM dw.orders WHERE amount > 500"
DEFINITION = [{"term": "large orders", "meaning": "An order is large when its amount is over 500."}]


def known():
    return snapshot(
        [
            table(
                "dw.orders",
                [
                    column("id", "string", "identifier"),
                    column("amount", "bigint", "measure"),
                    column(
                        "spread24h",
                        "double",
                        "measure",
                        description="Price spread over the last 24 hours, in percent",
                    ),
                ],
            )
        ]
    )


@pytest.fixture
def database():
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA dw")
        db.execute("CREATE TABLE dw.orders(id VARCHAR, amount BIGINT, spread24h DOUBLE)")
        db.executemany(
            "INSERT INTO dw.orders VALUES (?, ?, ?)",
            [("small", 100, 1.0), ("large", 900, 9.0)],
        )
        yield db


class Model:
    """Writes the same SPARQL each turn; records what it is told last."""

    def __init__(self):
        self.told: list[str] = []

    def converse(self, **request):
        self.told.append(request["messages"][-1]["content"][0]["text"])
        return {
            "output": {
                "message": {
                    "content": [{"toolUse": {"input": {"answerable": True, "sparql": SPARQL}}}]
                }
            },
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


def ontop(model, sqls, database):
    """A path whose translator gives `sqls` in turn, run on `database`."""
    given = iter(sqls)

    def run(_table, sql, *_checked):
        result = database.execute(sql)
        return QueryResult(
            [c[0] for c in result.description],
            [[None if v is None else str(v) for v in row] for row in result.fetchall()],
            0,
        )

    return sparql_path(
        project_id="p",
        client=model,
        model_id="test",
        today=DAY,
        translate=lambda *_: {"sql": next(given)},
        run_sql=lambda _: run,
    )


def twice(database):
    """The tokens of two writings: one answer's, counted twice."""
    once = ontop(Model(), [LOOSE], database)("orders", known()).tokens
    assert once
    return {k: 2 * v for k, v in once.items()}


def test_a_told_number_the_sql_lacks_sends_the_sparql_back_once(database):
    model = Model()
    with told_with(DEFINITION):
        result = ontop(model, [LOOSE, HELD], database)("large orders", known())
    assert result.status == "answered", result.message
    assert result.rows == [["large"]]
    assert len(model.told) == 2
    assert model.told[1].startswith(TOLD_UNHELD) and "500" in model.told[1]
    assert result.tokens == twice(database)


def test_an_answer_missing_a_part_of_it_yields_to_one_in_hand(database):
    # A path read after it has answered: it is not kept waiting for a second writing, and
    # an answer that leaves a part of the definition out is not read before it.
    model, answered = Model(), threading.Event()
    answered.set()
    with told_with(DEFINITION), heeding(answered):
        result = ontop(model, [LOOSE], database)("large orders", known())
        whole = ontop(Model(), [HELD], database)("large orders", known())
    assert (result.status, result.failure_code) == ("failed", ANSWERED_AFTER)
    assert len(model.told) == 1 and result.rows == []
    assert {k: 2 * v for k, v in result.tokens.items()} == twice(database)
    # One that leaves nothing out is its answer, in hand or not.
    assert (whole.status, whole.rows) == ("answered", [["large"]])


def test_a_rewrite_holding_no_more_of_it_keeps_the_first_answer(database):
    model = Model()
    with told_with(DEFINITION):
        result = ontop(model, [LOOSE, "SELECT id FROM dw.orders WHERE amount > 0"], database)(
            "large orders", known()
        )
    assert result.status == "answered", result.message
    assert result.sql == LOOSE
    assert len(model.told) == 2 and result.tokens == twice(database)


def test_a_sql_holding_the_definition_is_not_sent_back(database):
    model = Model()
    with told_with(DEFINITION):
        result = ontop(model, [HELD], database)("large orders", known())
    assert result.status == "answered" and result.rows == [["large"]]
    assert len(model.told) == 1


def test_a_number_of_a_read_columns_name_is_no_value_to_send_back_for(database):
    model = Model()
    spread = [{"term": "volatile", "meaning": "Volatile means a 24-hour spread above 5."}]
    with told_with(spread):
        result = ontop(model, ["SELECT id FROM dw.orders WHERE spread24h > 5"], database)(
            "volatile orders", known()
        )
    assert result.status == "answered", result.message
    assert len(model.told) == 1


def test_without_a_definition_in_hand_nothing_is_sent_back(database):
    model = Model()
    result = ontop(model, [LOOSE], database)("orders", known())
    assert result.status == "answered" and len(model.told) == 1


IN_WORDS = "A large order counts double."
WEIGHTED = "SELECT SUM(amount * CASE id WHEN 'large' THEN 2 ELSE 1 END) AS total FROM dw.orders"


class Reads(Model):
    """Beside the SPARQL, answers what is asked of the numbers the texts say in words."""

    def __init__(self, *given: dict):
        super().__init__()
        self.given, self.asked = list(given), 0

    def converse(self, **request):
        if request["toolConfig"]["toolChoice"].get("tool", {}).get("name") != TOOL:
            return super().converse(**request)
        self.asked += 1
        use = {"name": TOOL, "input": {"given": self.given}}
        return {
            "output": {"message": {"content": [{"toolUse": use}]}},
            "usage": {"inputTokens": 40, "outputTokens": 2},
        }


def ruled():
    seen = known()
    seen._document_rules = [{"kind": "rule", "about": "Orders", "says": IN_WORDS}]
    return seen


def test_a_number_a_document_says_in_words_is_read_and_no_sparql_is_sent_back(database):
    model = Reads({"id": "N0", "text": "T1", "words": "counts double", "numbers": [2]})
    with told_with([], ["weighted total"]):
        result = ontop(model, [WEIGHTED], database)("weighted total", ruled())
    assert (result.status, result.rows) == ("answered", [["1900"]]), result.message
    assert (len(model.told), model.asked) == (1, 1)
    # The reading's tokens are the answer's.
    alone = ontop(Model(), [LOOSE], database)("orders", known()).tokens
    assert sum(result.tokens.values()) == sum(alone.values()) + 42


def test_a_number_no_text_says_sends_the_sparql_back_and_is_never_answered(database):
    model = Reads({"id": "N0", "text": "", "words": "", "numbers": []})
    with told_with([], ["weighted total"]):
        result = ontop(model, [WEIGHTED, WEIGHTED], database)("weighted total", ruled())
    assert result.status != "answered" and result.rows == []
    # Asked about it once, whatever is written after.
    assert (len(model.told), model.asked) == (2, 1)
