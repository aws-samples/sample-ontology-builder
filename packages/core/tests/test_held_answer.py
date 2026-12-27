"""A held definition on the answer path (spec_attempt.read_held, answer._by_spec): placed
right after the spec is written, its hand-written twin sent back once in the same round as
the told checks, then applied over or refused; an id held nowhere sent back; a number of a
definition held in parts written elsewhere sent back, then said. Scripted engine, no model."""

from collections.abc import Sequence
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
from core.query.previous_answer import PreviousAnswer, following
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
    also: Sequence[dict] = (),
    **more,
):
    """`question` answered where `name` is told by `words`, and `also` replied."""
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
        answered=[{"term": name, "meaning": words, "asked": "formula"}, *also],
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


def test_written_by_hand_in_place_of_a_question_back_it_is_sent_back_as_a_first_reading_is():
    d = score()
    asks = {"kind": "term", "term": "order", "question": "By what order?", "options": []}
    asking = {"answerable": False, "clarify": asks}
    engine = Writes([asking, by_customer(SWAPPED), by_customer({"definition": d.id})])
    found = asked(engine, d, look_again=True)
    assert rows(found) == RIGHT and len(engine.asked) == 3
    assert "[held.hand_written]" in str(engine.asked[2].failed[1])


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


# The word a person gave a limit of 0.3 before, their words, and questions of the rows on the
# other side of it: by its number alone, by it and the word, the rest, each kind, and by one
# breakdown more.
OTHER_SIDE = {
    "en": (
        "high risk",
        "high risk: overdue ratio over 0.3",
        "How many have an overdue ratio of 0.3 or less?",
        "Not the high risk ones: how many are 30% or less?",
        "How many are not high risk?",
        "How many are high risk, and how many are not?",
        "By customer?",
    ),
    "ko": (
        "고위험",
        "고위험: 연체율 0.3 초과",
        "연체율이 0.3 이하인 것은 몇 건이야?",
        "고위험 말고 30% 이하는 몇 건이야?",
        "고위험이 아닌 것은 몇 건이야?",
        "고위험인 것과 아닌 것은 각각 몇 건이야?",
        "고객별로는?",
    ),
    "ja": (
        "高リスク",
        "高リスク: 延滞率が0.3超",
        "延滞率が0.3以下のものは何件?",
        "高リスクではなく、30%以下のものは何件?",
        "高リスクではないものは何件?",
        "高リスクのものとそうでないものはそれぞれ何件?",
        "顧客別では?",
    ),
}
LANGUAGES = pytest.mark.parametrize("language", sorted(OTHER_SIDE))


@LANGUAGES
def test_a_condition_the_question_states_is_counted_as_stated_beside_a_word_of_its_number(language):
    """2026-12-27: "what about those under 700?" after "big orders" (700 or more) was answered
    with the big orders: the condition was sent back as the word written otherwise, then
    replaced by it."""
    name, words, alone, beside, others, each, after = OTHER_SIDE[language]
    d = high().model_copy(update={"term": name, "words": words})
    count = {"table": "bank.risk", "aggregation": "count", "label": "n"}
    under = {"table": "bank.risk", "column": "overdue_ratio", "op": "<=", "value": "0.3"}
    wrote = {"answerable": True, "measures": [count], "filters": [under]}
    before = {"told_earlier": [name]}
    # The word is no word of this question: nothing is asked of it.
    engine = Writes([wrote])
    found = asked(engine, d, words, name, alone, **before)
    assert (found.status, found.rows, len(engine.asked)) == ("answered", [["2"]], 1)
    # Of one that says it, its writer is asked once which it is; written so again, it stands.
    for question in (beside, others):
        engine = Writes([wrote])
        found = asked(engine, d, words, name, question, **before)
        assert (found.status, found.rows, len(engine.asked)) == ("answered", [["2"]], 2), question
        assert "질문이 따로 말한 조건이면 그대로 두세요" in str(engine.asked[1].failed[1])
        assert not {"held.applied_over", "held.otherwise"} & {n.code for n in found.notes}
    # Beside the word itself, there is nothing to ask.
    kinds = [({"definition": d.id}, "word"), (under, "rest")]
    both = [{**count, "label": label, "filters": [c]} for c, label in kinds]
    engine = Writes([{"answerable": True, "measures": both}])
    found = asked(engine, d, words, name, each, **before)
    assert (found.status, found.rows, len(engine.asked)) == ("answered", [["1", "2"]], 1)
    # Kept by the question after it.
    previous = PreviousAnswer(
        question=beside, engine="queryspec", sql="SELECT 1", spec=QuerySpec.model_validate(wrote)
    )
    engine = Writes([{**wrote, "dimensions": BY_CUSTOMER, "edits_previous": True}])
    with following(previous):
        found = asked(engine, d, words, name, after, **before)
    assert found.status == "answered" and sorted(found.rows) == [["c1", "1"], ["c2", "1"]]
    assert len(engine.asked) == 1
    # So is one that is no side of the word: beside it, its writer is asked, and keeps it.
    grace = {**under, "op": "between", "value": ["0.1", "0.3"]}
    wrote = {**wrote, "filters": [grace], "dimensions": BY_CUSTOMER}
    kept = QuerySpec.model_validate(wrote)
    previous = PreviousAnswer(question="0.1, 0.3", engine="queryspec", sql="SELECT 1", spec=kept)
    engine = Writes([wrote | {"edits_previous": True}])
    with following(previous):
        found = asked(engine, d, words, name, f"{name}? {after}", **before)
    assert found.status == "answered" and sorted(found.rows) == [["c1", "1"], ["c2", "1"]]
    assert len(engine.asked) == 2
    # And one told by the reply on another word.
    engine = Writes([wrote])
    reply = {"term": "x", "meaning": "0.1 - 0.3", "asked": "x?"}
    found = asked(engine, d, words, name, f"x, {name}? {after}", also=[reply], **before)
    assert found.status == "answered" and sorted(found.rows) == [["c1", "1"], ["c2", "1"]]
    assert len(engine.asked) == 2
    # The word with a limit of its writer's is the word: applied over, and said.
    over = {**wrote, "dimensions": [], "filters": [{**under, "op": ">="}]}
    found = asked(Writes([over]), d, words, name, f"{name}?", **before)
    assert (found.status, found.rows) == ("answered", [["1"]])
    assert "held.applied_over" in [n.code for n in found.notes]


def test_a_definition_told_for_another_question_is_held_to_none_that_says_nothing_of_it():
    """A margin of 30% of the amount, then the sales at a discount of 10%: 0.9 of the amount was
    to be the margin."""
    d = score()
    before = {"told_earlier": ["risk score"]}
    spec = by_customer(SWAPPED)
    plain = "average of 0.4 behaviour and 0.6 relation by customer"
    engine = Writes([spec])
    found = asked(engine, d, question=plain, **before)
    assert found.status == "answered" and len(engine.asked) == 1
    assert found.spec.measures[0].expression.held is None
    # Told in reply to the question, or said by its writer to be it: it is held to.
    label = [{**spec["measures"][0], "label": "Risk score"}]
    for question, wrote, options in (
        (plain, spec, {}),
        (plain, spec | {"used_terms": ["risk score"]}, before),
        (plain, spec | {"restricting": [{"words": "risk score", "by": ["behaviour"]}]}, before),
        (plain, spec | {"assumed_terms": [{"term": "risk score", "meaning": "m"}]}, before),
        (plain, spec | {"measures": label}, before),
    ):
        engine = Writes([wrote])
        found = asked(engine, d, question=question, **options)
        assert len(engine.asked) == 2 and "[held.hand_written]" in str(engine.asked[1].failed[1])
        assert found.spec.measures[0].expression.held == d.tag(), question
    # Referred to in one place and written otherwise in another: its writer is asked which.
    twice = [*by_customer({"definition": d.id})["measures"], {**spec["measures"][0], "label": "b"}]
    engine = Writes([spec | {"measures": twice}])
    found = asked(engine, d, question=plain, **before)
    assert found.status == "answered" and len(engine.asked) == 2
    assert [m.expression.held for m in found.spec.measures] == [d.tag(), None]
    # Set aside by its writer, whatever says it.
    for aside in (
        {"excluded_terms": ["risk score"]},
        {"measures": [{**spec["measures"][0], "excluded_terms": ["risk score"]}]},
    ):
        engine = Writes([spec | aside])
        found = asked(engine, d, question="not the risk score, the other one", **before)
        assert len(engine.asked) == 1 and found.spec.measures[0].expression.held is None


# A word told by a formula, and questions that name it for another figure: its own number
# changed, and the word set aside.
OTHER_FIGURE = {
    "en": (
        "margin",
        "margin: 30% of behaviour",
        "With a margin of 25%?",
        "Not the margin: at 10% off?",
    ),
    "ko": ("마진", "마진: 행동 점수의 30%", "마진을 25%로 보면?", "마진 말고 10% 할인하면?"),
    "ja": (
        "マージン",
        "マージン: 行動の30%",
        "マージンを25%とすると?",
        "マージンではなく、10%割引すると?",
    ),
}


@pytest.mark.parametrize("language", sorted(OTHER_FIGURE))
def test_a_figure_by_the_person_s_own_number_is_no_miscopy_of_the_word_it_names(language):
    """2026-12-27: "with a margin of 25%?" was answered with the margin of 30%, and "not the
    margin, the revenue at a 10% discount" with the margin."""
    name, words, changed, aside = OTHER_FIGURE[language]

    def of(share: float) -> dict:
        return {"op": "*", "left": col("behaviour"), "right": {"number": share}}

    d = score(words, of(0.3)).model_copy(update={"term": name})
    before = {"told_earlier": [name]}
    used = {"used_terms": [name]}
    kinds = [(changed, 0.25, used), (changed, 0.25, {}), (aside, 0.9, {})]
    # Named beside another figure, whose number no one wrote: its writer says it used none of it.
    kinds += [(f"{name} / cost?", 0.7, {})]
    for question, share, records in kinds:
        engine = Writes([by_customer(of(share)) | records])
        found = asked(engine, d, words, name, question, **before)
        assert found.status == "answered" and len(engine.asked) == 2, question
        assert "다른 수치의 식이면 그대로 두세요" in str(engine.asked[1].failed[1])
        assert rows(found) == [["c1", f"{10 * share:g}"], ["c2", "0"], ["c3", f"{5 * share:g}"]]
        # What the word it says is not computed by is said.
        assert [n.params for n in found.notes if n.code == "held.otherwise"] == [{"term": name}]
    # Beside the word itself there is no more to say.
    both = [avg_of({"definition": d.id}, name), avg_of(of(0.25), "25%")]
    spec = by_customer(of(0.25)) | {"measures": both}
    found = asked(Writes([spec]), d, words, name, changed, **before)
    assert found.status == "answered" and sorted(found.rows)[0][1:] == ["3.0", "2.5"]
    assert "held.otherwise" not in [n.code for n in found.notes]
    # A number that is nobody's, of what its writer says is the word: the word's own.
    for question in (f"{name}?", changed):
        found = asked(Writes([by_customer(of(0.2)) | used]), d, words, name, question, **before)
        assert rows(found) == [["c1", "3"], ["c2", "0"], ["c3", "1.5"]]
        assert "held.applied_over" in [n.code for n in found.notes]


def test_a_figure_in_the_place_of_the_one_the_answer_before_computed_is_its_writers():
    d = score()
    first = QuerySpec.model_validate(by_customer({"definition": d.id}))
    previous = PreviousAnswer(
        question="average risk score by customer", engine="queryspec", sql="SELECT 1", spec=first
    )
    gone = {"part": "definition", "previous": d.id, "now": "0.4 x behaviour + 0.6 x relation"}
    wrote = by_customer(SWAPPED) | {"edits_previous": True, "changed": [gone]}
    engine = Writes([wrote])
    with following(previous):
        found = asked(
            engine, d, question="and with the weights turned?", told_earlier=["risk score"]
        )
    assert len(engine.asked) == 2 and "그대로 두세요" in str(engine.asked[1].failed[1])
    assert found.status == "answered" and found.spec.measures[0].expression.held is None
    # The question says no word that it is not computed by.
    assert "held.otherwise" not in [n.code for n in found.notes]
    # Set aside by its writer, there is nothing to ask.
    engine = Writes([wrote | {"excluded_terms": ["risk score"]}])
    with following(previous):
        found = asked(
            engine, d, question="and with the weights turned?", told_earlier=["risk score"]
        )
    assert len(engine.asked) == 1 and found.spec.measures[0].expression.held is None
