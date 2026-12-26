"""A held definition on the answer path (spec_attempt.read_held, answer._by_spec): placed
right after the spec is written, its hand-written twin sent back once in the same round as
the told checks, then applied over or refused; an id held nowhere sent back; a number of a
definition held in parts written elsewhere sent back, then said. Scripted engine, no model."""

from dataclasses import dataclass, field

import pytest
from test_plan_held import (
    RISK,
    ROWS,
    SCORE,
    SCORE_WORDS,
    SOURCE,
    SWAPPED,
    avg_of,
    col,
    high,
    score,
)
from test_query_semantics import TODAY, on_duck, snapshot

from core.knowledge.model import TermKnowledge
from core.query.answer import answer
from core.query.engines import Authored, SpecRequest
from core.query.held import HeldDefinition
from core.query.path import Path, PathAnswer
from core.query.plan.held import parts_of
from core.query.spec import QuerySpec

BY_CUSTOMER = [{"table": "bank.risk", "column": "customer_id", "label": "customer"}]
RIGHT = [["c1", "6"], ["c2", "4"], ["c3", "5"]]


@dataclass
class Writes:
    """An engine writing the specs given in turn (the last again), each request kept."""

    specs: list[dict]
    name: str = "scripted"
    asked: list[SpecRequest] = field(default_factory=list)

    def author(self, request: SpecRequest) -> Authored:
        self.asked.append(request)
        spec = self.specs[min(len(self.asked), len(self.specs)) - 1]
        return Authored(QuerySpec.model_validate(spec), {})


class NoModel:
    def converse(self, **request):
        raise AssertionError("a scripted answer asks no model")


def asked(
    engine: Writes,
    held: HeldDefinition | None,
    words: str = SCORE_WORDS,
    name: str = "risk score",
    question: str = "average risk score by customer",
    **more,
):
    term = TermKnowledge(
        term=name,
        meaning=words,
        source=SOURCE,
        added_by="u",
        added_at=TODAY,
        held=held.model_dump(mode="json") if held else None,
    )
    snap = snapshot([RISK]).model_copy(update={"terms": [term]})
    return answer(
        question,
        snap,
        client=NoModel(),
        model_id="m",
        engine=engine,
        run_sql=on_duck(snap, ROWS),
        today=TODAY,
        answered=[{"term": name, "meaning": words, "asked": "formula"}],
        check=False,
        **{"later": (), **more},
    )


def by_customer(expression: dict) -> dict:
    return {"answerable": True, "measures": [avg_of(expression)], "dimensions": BY_CUSTOMER}


def rows(found) -> list[list[str]]:
    return sorted([[r[0], str(float(r[1])).removesuffix(".0")] for r in found.rows])


def test_a_reference_is_answered_as_defined_on_the_first_reading():
    d = score()
    engine = Writes([by_customer({"definition": d.id})])
    found = asked(engine, d)
    assert found.status == "answered" and rows(found) == RIGHT
    assert len(engine.asked) == 1  # the told numbers are found once it is placed
    assert "held.applied" in [n.code for n in found.notes]
    assert found.spec.measures[0].expression.held == d.tag()


def test_a_reference_by_the_definition_s_word_is_one_by_its_id():
    """Its writer gave the word where the id goes, and the question ended unanswered."""
    d = score()
    engine = Writes([by_customer({"definition": "Risk score"})])
    found = asked(engine, d)
    assert rows(found) == RIGHT and len(engine.asked) == 1
    assert found.spec.measures[0].expression.held == d.tag()


def test_a_formula_written_by_hand_otherwise_is_sent_back_once_then_the_reference_stands():
    d = score()
    engine = Writes([by_customer(SWAPPED), by_customer({"definition": d.id})])
    found = asked(engine, d)
    assert rows(found) == RIGHT and len(engine.asked) == 2
    sent = str(engine.asked[1].failed[1])
    assert "[held.hand_written]" in sent and d.id in sent


def test_written_otherwise_twice_it_is_applied_over_and_said():
    d = score()
    found = asked(Writes([by_customer(SWAPPED)]), d)
    assert rows(found) == RIGHT
    assert "held.applied_over" in [n.code for n in found.notes]


def test_written_otherwise_twice_in_two_places_it_is_refused():
    d = score()
    two = {
        "answerable": True,
        "measures": [avg_of(SWAPPED), avg_of(SWAPPED, "again")],
        "dimensions": BY_CUSTOMER,
    }
    found = asked(Writes([two]), d)
    assert found.status == "not_answerable" and found.refusal.code == "held.unapplied"


def test_a_part_of_a_wider_figure_written_again_is_its_writer_s_own_number():
    """BIRD-Interact m1 disaster_1: a ratio over the columns a definition reads, and one more,
    was to be the definition or refused; asked which it is, its writer keeps it."""
    d = score()
    part = {"op": "/", "left": col("behaviour"), "right": col("relation")}
    wider = by_customer({"op": "*", "left": part, "right": col("overdue_ratio")})
    engine = Writes([wider])
    found = asked(engine, d)
    assert found.status == "answered" and len(engine.asked) == 2
    assert "그대로 두세요" in str(engine.asked[1].failed[1])
    assert "held.applied_over" not in [n.code for n in found.notes]
    assert found.spec.measures[0].expression.op == "*"
    # In two places as well: neither is refused for the other.
    turned = {"op": "/", "left": col("relation"), "right": col("behaviour")}
    second = avg_of({"op": "*", "left": turned, "right": col("overdue_ratio")}, "again")
    two = {**wider, "measures": [*wider["measures"], second]}
    assert asked(Writes([two]), d).status == "answered"
    # Beside one that is the definition written otherwise, that one alone is applied over.
    mixed = {**wider, "measures": [*wider["measures"], avg_of(SWAPPED, "score")]}
    over = asked(Writes([mixed]), d)
    assert over.status == "answered"
    assert [n.params["term"] for n in over.notes if n.code == "held.applied_over"] == [d.term]
    assert over.spec.measures[0].expression.held is None
    assert over.spec.measures[1].expression.held == d.tag()


def test_written_as_defined_by_hand_it_is_the_definition_unsent():
    d = score()
    engine = Writes([by_customer(SCORE)])
    found = asked(engine, d)
    assert rows(found) == RIGHT and len(engine.asked) == 1
    assert found.spec.measures[0].expression.held == d.tag()


def test_an_id_held_nowhere_is_sent_back_then_refused():
    d = score()
    engine = Writes([by_customer({"definition": "d00000000"})])
    found = asked(engine, d)
    assert len(engine.asked) == 2 and "[held.unknown]" in str(engine.asked[1].failed[1])
    assert found.refusal.code == "held.unknown"


def test_a_number_held_in_parts_written_elsewhere_is_sent_back_then_said():
    whole = score()
    parts = whole.model_copy(update={"whole": False, "parts": parts_of(whole.figure)})
    engine = Writes([by_customer(SWAPPED)])
    found = asked(engine, parts)
    assert len(engine.asked) == 2 and "[told.misbound]" in str(engine.asked[1].failed[1])
    assert "told.misbound" in [n.code for n in found.notes]


def test_a_definition_of_a_turn_before_is_checked_only_where_the_spec_says_it_is_used():
    """BIRD-Interact r1t virtual_10: one group of fans was defined, the next question asked of
    another by a number of its own, and was sent back for the first's."""
    whole = score()
    parts = whole.model_copy(update={"whole": False, "parts": parts_of(whole.figure)})
    before = {"told_earlier": ["risk score"]}
    engine = Writes([by_customer(SWAPPED)])
    found = asked(engine, parts, question="average of 0.4 behaviour and 0.6 relation", **before)
    assert found.status == "answered" and len(engine.asked) == 1
    assert "told.misbound" not in [n.code for n in found.notes]
    # Said to be used, however it is written, it is.
    for used in ("risk score", "Risk  Score"):
        engine = Writes([by_customer(SWAPPED) | {"used_terms": [used]}])
        found = asked(engine, parts, **before)
        assert len(engine.asked) == 2 and "[told.misbound]" in str(engine.asked[1].failed[1])
        assert "told.misbound" in [n.code for n in found.notes]


@pytest.mark.parametrize(
    ("measures", "code"),
    [
        ([avg_of(SWAPPED), avg_of(SWAPPED, "again")], "held.unapplied"),
        ([avg_of({"definition": "d00000000"})], "held.unknown"),
    ],
)
def test_a_question_its_writer_wrote_against_its_definition_twice_is_a_later_path_s(measures, code):
    """Three questions of BIRD-Interact r1t ended so, the paths after it never asked."""
    took = []

    def run(question, known, periods):
        took.append(question)
        return PathAnswer(status="answered", sql="SELECT 1 AS n", columns=["n"], rows=[["1"]])

    spec = {"answerable": True, "measures": measures, "dimensions": BY_CUSTOMER}
    engine = Writes([spec])
    found = asked(engine, score(), later=[Path("direct", run)])
    assert found.status == "answered" and found.engine == "direct"
    assert took == ["average risk score by customer"] and len(engine.asked) == 2
    [left] = [f for f in found.fallthrough if f.engine == "queryspec"]
    assert (left.kind, left.code) == ("compile", code)


def test_no_definition_held_reads_as_before():
    engine = Writes([by_customer(SCORE)])
    found = asked(engine, None)
    assert rows(found) == RIGHT and len(engine.asked) == 1
    assert not any(n.code.startswith("held.") for n in found.notes)
    assert found.spec.measures[0].expression.held is None


def months(condition: dict) -> dict:
    count = {"table": "bank.risk", "aggregation": "count", "label": "months"}
    return {
        "answerable": True,
        "measures": [count],
        "filters": [condition],
        "dimensions": BY_CUSTOMER,
    }


def test_a_condition_reference_filters_as_defined():
    # Placed as a tree of one, read past the concepts placed before (defined_concepts).
    d = high()
    words = "high risk: overdue ratio over 0.3"
    engine = Writes([months({"definition": d.id})])
    found = asked(engine, d, words, "high risk", "high-risk months by customer")
    assert found.status == "answered" and rows(found) == [["c3", "1"]]
    assert found.spec.filters[0].held == d.tag()


@pytest.mark.parametrize("recorded", ["word", "id", "nothing"])
def test_a_word_whose_rows_a_reference_keeps_is_never_told_as_left_out(recorded):
    """Recorded (`restricting`) by its id, by its word or by nothing: it is kept."""
    d = high()
    by = {"word": ["high risk"], "id": [d.id], "nothing": []}[recorded]
    spec = months({"definition": d.id}) | {"restricting": [{"words": "high risk", "by": by}]}
    engine = Writes([spec])
    words = "high risk: overdue ratio over 0.3"
    found = asked(engine, d, words, "high risk", "months of high risk by customer")
    assert found.status == "answered" and rows(found) == [["c3", "1"]]
    assert len(engine.asked) == 1
    assert not any(n.code.startswith("sent_back.") for n in found.notes)
    # Of no condition it is still told: every month counted.
    engine = Writes([spec | {"filters": []}])
    found = asked(engine, d, words, "high risk", "months of high risk by customer")
    assert len(engine.asked) == 2
    assert "sent_back.restricting_dropped" in [n.code for n in found.notes]


def test_a_tree_filter_the_question_wrote_is_read_with_no_definition_held():
    tree = {
        "any_of": [
            {"table": "bank.risk", "column": "overdue_ratio", "op": ">", "value": "0.4"},
            {"table": "bank.risk", "column": "utilization_ratio", "op": ">", "value": "0.2"},
        ]
    }
    found = asked(Writes([months(tree)]), None, "", "high risk", "high-risk months by customer")
    assert found.status == "answered" and rows(found) == [["c2", "1"], ["c3", "1"]]
