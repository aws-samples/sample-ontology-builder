"""A reply minted into a held definition (terms.term_from_text, plan/held.minted): asked of a
reply that writes a number or a word asked as a computed figure or a condition, every other
term call as it was."""

import json
from typing import Any

import pytest
from test_held_answer import BY_CUSTOMER, RIGHT, NoModel, Writes, rows
from test_plan_held import RISK, ROWS, SCORE, SOURCE, avg_of, col, num, times
from test_query_semantics import TODAY, on_duck, snapshot

from core.bedrock import READING_ANSWER_TOKENS, SHORT_ANSWER_TOKENS
from core.knowledge.identifiers import validate_read
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge, TermKnowledge, TermRef
from core.query.answer import answer
from core.query.held import HeldDefinition, held_of
from core.query.spec import Clarification
from core.query.terms import TermDraft, held_rule, holds_structure, system, term_from_text

SNAP = snapshot([RISK])
# The id a project's knowledge gives the table: none of the names its source has for it.
BY_ID = "table_" + "a" * 32


class Scripted:
    """A model client answering record_term with `draft`, every request kept."""

    def __init__(self, draft: dict) -> None:
        self.draft, self.calls = draft, []

    def converse(self, **request):
        self.calls.append(request)
        return {
            "output": {"message": {"content": [{"toolUse": {"input": self.draft}}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


ASKED = Clarification(term="risk score", question="How is the risk score computed?")
COMPUTED = ASKED.model_copy(update={"reads_as": "computed"})
SAID = "risk score = 0.6 x behaviour + 0.4 x relation"


def mint(said: str, draft: dict, asked: Clarification = ASKED, snap=SNAP):
    client = Scripted(draft)
    term = term_from_text(asked, said, snap, client, "m", source=SOURCE, added_by="u")
    return term, client.calls[0]


def test_a_reply_writing_no_number_of_a_word_asked_its_meaning_is_asked_as_before():
    assert not holds_structure(ASKED, "the usual one")
    term, request = mint("the usual one", {"meaning": "the usual score"})
    schema = TermDraft.model_json_schema()
    schema.pop("title", None)
    assert request["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"] == schema
    assert request["system"][0]["text"] == system()
    assert request["inferenceConfig"] == {"maxTokens": SHORT_ANSWER_TOKENS}
    assert "held" not in request["messages"][0]["content"][0]["text"]
    assert term.held is None


def test_a_formula_with_the_person_s_numbers_is_minted_whole():
    assert holds_structure(ASKED, SAID) and holds_structure(COMPUTED, "behaviour and relation")
    term, request = mint(
        SAID, {"meaning": "a weighted score", "table": "bank.risk", "figure": SCORE}
    )
    schema = request["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert {"table", "figure", "condition"} <= set(schema["properties"])
    # No other definition held: no reference offered.
    assert "definition" not in schema["$defs"]["Expression"]["properties"]
    assert request["system"][0]["text"] == system() + held_rule()
    assert request["inferenceConfig"] == {"maxTokens": READING_ANSWER_TOKENS}
    held = held_of(term)
    assert held is not None and held.whole and held.words == SAID
    assert held.figure is not None and held.figure.op == "+"


def test_an_invented_number_holds_the_parts_and_a_bad_structure_none_but_the_meaning():
    invented = {
        "meaning": "m",
        "table": "bank.risk",
        "figure": {"op": "+", "left": SCORE, "right": num(5)},
    }
    held = held_of(mint(SAID, invented)[0])
    assert held is not None and not held.whole and len(held.parts) == 2
    broken = {"meaning": "a weighted score", "table": "bank.risk", "figure": {"op": "+"}}
    term, _ = mint(SAID, broken)
    assert term.held is None and term.meaning.startswith("a weighted score")


def test_a_definition_held_already_is_offered_by_id_to_refer_to():
    first = held_of(mint(SAID, {"meaning": "m", "table": "bank.risk", "figure": SCORE})[0])
    assert isinstance(first, HeldDefinition)
    taught = TermKnowledge(
        term="risk score",
        meaning="m",
        source=SOURCE,
        added_by="u",
        added_at=SNAP.created_at,
        held=first.model_dump(mode="json"),
    )
    snap = SNAP.model_copy(update={"terms": [taught]})
    flag = {
        "meaning": "m",
        "table": "bank.risk",
        "condition": {"compared": {"expression": {"definition": first.id}, "op": ">", "value": 5}},
    }
    asked = Clarification(term="high score", question="When is a score high?")
    term, request = mint("high score: risk score over 5", flag, asked, snap)
    schema = request["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert schema["$defs"]["Expression"]["properties"]["definition"]["type"] == "string"
    assert first.id in request["messages"][0]["content"][0]["text"]
    held = held_of(term)
    assert held is not None and held.whole and held.kind == "condition"


def test_a_weight_on_a_column_the_catalog_lacks_is_not_held():
    draft = {"meaning": "m", "table": "bank.risk", "figure": times(num(0.6), col("missing"))}
    assert mint("0.6 x missing", draft)[0].held is None


def test_a_draft_writing_a_number_past_every_finite_one_holds_no_definition_but_its_meaning():
    segment = {"table": "bank.risk", "column": "segment", "numbers": [{"value": "A", "number": 1}]}
    # As a model's JSON reads (1e999 is no double): never minted, its meaning kept.
    for mapped in (
        {**segment, "otherwise": float("inf")},
        {**segment, "numbers": [{"value": "A", "number": float("nan")}]},
    ):
        draft = {"meaning": "a graded score", "table": "bank.risk", "figure": {"mapped": mapped}}
        term, _ = mint("segment score: A is 1, any other 1e999", draft, COMPUTED)
        assert term.held is None and term.meaning.startswith("a graded score")


# A project's tables have ids of their own, and the reader of replies names a table as its source
# does (`database.table`).


def by_id(*tables: TableKnowledge) -> KnowledgeSnapshot:
    found = snapshot(
        tables or [RISK.model_copy(update={"id": BY_ID})],
        schema_version=3,
        identifier_format="scoped-v1",
        identifier_manifest="manifest",
    )
    validate_read(found)
    return found


def naming(written: Any, table: str) -> Any:
    """What is written of the table, naming it `table`."""
    return json.loads(json.dumps(written).replace('"bank.risk"', json.dumps(table)))


def tables_in(written: Any) -> set[str]:
    """Every table that is named in it."""
    if isinstance(written, list):
        return set().union(*map(tables_in, written))
    if not isinstance(written, dict):
        return set()
    own = {v for k, v in written.items() if k == "table" and v}
    return own.union(*map(tables_in, written.values()))


SCORED = {
    "meaning": "a weighted score",
    "refers": [{"table": "bank.risk", "column": "behaviour"}, {"table": "bank.risk"}],
    "table": "bank.risk",
    "figure": SCORE,
}
LATE_A = [
    {"table": "bank.risk", "column": "overdue_ratio", "op": ">", "value": "0.3"},
    {"table": "bank.risk", "column": "segment", "op": "=", "value": "A"},
]


@pytest.mark.parametrize("written", ["Bank.Risk", "bank.risk", "Risk", "risk", BY_ID])
def test_a_table_named_as_its_source_has_it_is_the_one_the_knowledge_holds(written):
    """By its name alone, or in small letters, too. A definition and a reference by the name were
    of no table, and were dropped with nothing said."""
    capitals = {"id": BY_ID, "database": "Bank", "name": "Risk"}
    known = by_id(RISK.model_copy(update=capitals))
    term, _ = mint(SAID, naming(SCORED, written), snap=known)
    held = held_of(term)
    assert held is not None and held.whole and held.kind == "figure"
    assert tables_in(term.held) == {BY_ID}
    assert term.refers == [TermRef(table=BY_ID, column="behaviour"), TermRef(table=BY_ID)]
    draft = {"meaning": "m", "table": "bank.risk", "condition": {"all_of": LATE_A}}
    asked = Clarification(term="high risk", question="When is a customer of high risk?")
    term, _ = mint("overdue over 0.3 in segment A", naming(draft, written), asked, known)
    held = held_of(term)
    assert held is not None and held.whole and held.kind == "condition"
    assert tables_in(term.held) == {BY_ID}
    # A number the person did not say is held in no definition still, and its parts are.
    wider = {**SCORED, "figure": {"op": "+", "left": SCORE, "right": num(5)}}
    held = held_of(mint(SAID, naming(wider, written), snap=known)[0])
    assert held is not None and not held.whole and len(held.parts) == 2


def test_a_name_that_two_tables_have_is_of_neither():
    mine = RISK.model_copy(update={"id": BY_ID})
    other = RISK.model_copy(update={"id": "table_" + "b" * 32})
    elsewhere = other.model_copy(update={"database": "shop"})
    for known, written, whole in (
        (by_id(mine, other), "bank.risk", False),  # of two sources
        (by_id(mine, elsewhere), "risk", False),
        (by_id(mine, elsewhere), "bank.risk", True),
        (by_id(mine, other), BY_ID, True),
    ):
        term, _ = mint(SAID, naming(SCORED, written), snap=known)
        assert (term.held is not None) == whole == bool(term.refers), written
        assert term.meaning.startswith("a weighted score")


def test_what_a_reply_defines_answers_the_question_it_was_asked_for():
    known = by_id()
    term, _ = mint(SAID, SCORED, snap=known)
    held = held_of(term)
    assert held is not None
    view = known.model_copy(update={"terms": [term]})
    for figure in ({"definition": held.id}, SCORE):  # by its id, or written out as it is
        of_each = {"measures": [avg_of(figure)], "dimensions": BY_CUSTOMER}
        engine = Writes([naming({"answerable": True, **of_each}, BY_ID)])
        found = answer(
            "average risk score by customer",
            view,
            client=NoModel(),
            model_id="m",
            engine=engine,
            run_sql=on_duck(view, {BY_ID: ROWS["bank.risk"]}),
            today=TODAY,
            answered=[{"term": term.term, "meaning": term.meaning, "asked": "formula"}],
            later=(),
            check=False,
        )
        assert found.status == "answered" and rows(found) == RIGHT, found.message
        assert found.spec.measures[0].expression.held == held.tag() and len(engine.asked) == 1
