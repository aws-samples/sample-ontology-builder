"""A held definition on the answer path (spec_attempt.read_held, answer._by_spec): placed
right after the spec is written, its hand-written twin sent back once in the same round as
the told checks, then applied over or refused; an id held nowhere sent back; a number of a
definition held in parts written elsewhere sent back, then said. Scripted engine, no model."""

from dataclasses import dataclass, field

from test_plan_held import (
    RISK,
    ROWS,
    SCORE,
    SCORE_WORDS,
    SOURCE,
    SWAPPED,
    avg_of,
    score,
)
from test_query_semantics import TODAY, on_duck, snapshot

from core.knowledge.model import TermKnowledge
from core.query.answer import answer
from core.query.engines import Authored, SpecRequest
from core.query.held import HeldDefinition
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


def asked(engine: Writes, held: HeldDefinition | None, words: str = SCORE_WORDS):
    term = TermKnowledge(
        term="risk score",
        meaning=words,
        source=SOURCE,
        added_by="u",
        added_at=TODAY,
        held=held.model_dump(mode="json") if held else None,
    )
    snap = snapshot([RISK]).model_copy(update={"terms": [term]})
    return answer(
        "average risk score by customer",
        snap,
        client=NoModel(),
        model_id="m",
        engine=engine,
        run_sql=on_duck(snap, ROWS),
        today=TODAY,
        answered=[{"term": "risk score", "meaning": words, "asked": "formula"}],
        later=(),
        check=False,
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


def test_no_definition_held_reads_as_before():
    engine = Writes([by_customer(SCORE)])
    found = asked(engine, None)
    assert rows(found) == RIGHT and len(engine.asked) == 1
    assert not any(n.code.startswith("held.") for n in found.notes)
    assert found.spec.measures[0].expression.held is None
