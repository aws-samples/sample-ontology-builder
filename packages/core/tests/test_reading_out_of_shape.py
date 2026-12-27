"""A reading that is no spec (a field none has, a list with a bracket too few) says nothing of the
question: the one after it is read as that one would have been, once, whichever reading it was. It
takes the turn of no mistake a reading after it makes, and hides none (answer._spec_path)."""

import sys
from pathlib import Path as FilePath

import pytest

from core.query.intent import IntentError
from core.query.path import Path, PathAnswer
from core.query.spec import QuerySpec

sys.path.insert(0, str(FilePath(__file__).parent))
from test_empty_items import ran
from test_held_answer import asked as asked_of_a_score
from test_held_answer import by_customer, rows
from test_left_empty_told import (
    ASKED,
    PAINT_OR_NONE,
    UNKNOWN,
    Reviews,
    Writes,
    by_spec,
    codes,
    cost,
)
from test_plan_held import SWAPPED, score
from test_relationship_kept import FIRST, by_label, readiness
from test_relationship_kept import ask as ask_of_cabins

NO_SPEC = IntentError("not a spec", '{"measures": "[{"}')
FULL = cost(PAINT_OR_NONE)
UNREADABLE = cost(measures=[UNKNOWN])  # a column no table has: told so, read once more


def ended(*specs, **options):
    """How a question of these readings ends, a later path there to answer it."""
    later = PathAnswer(status="answered", sql="SELECT 1 AS n", columns=["n"], rows=[["1"]])
    engine = Writes(*specs)
    found = by_spec(engine, later=[Path("direct", lambda *_: later)], **options)
    return found, len(engine.asked)


@pytest.mark.parametrize(
    "specs", [(NO_SPEC, UNREADABLE, FULL), (UNREADABLE, NO_SPEC, FULL), (NO_SPEC, FULL)]
)
def test_it_takes_the_turn_of_no_other_mistake(specs):
    found, readings = ended(*specs)
    assert (found.status, found.engine, readings) == ("answered", "queryspec", len(specs))
    assert found.spec == QuerySpec.model_validate(FULL)
    told = "unreadable" if specs[-2] is NO_SPEC else "compile"
    assert [c for c in codes(found) if c.startswith("answer.retried")] == [f"answer.retried_{told}"]


@pytest.mark.parametrize(
    "specs",
    [(NO_SPEC, NO_SPEC, FULL), (NO_SPEC, UNREADABLE, NO_SPEC), (NO_SPEC, UNREADABLE, UNREADABLE)],
)
def test_once_and_the_other_mistakes_as_often_as_without_it(specs):
    found, readings = ended(*specs)
    assert (found.engine, readings) == ("direct", 2 if specs[1] is NO_SPEC else 3)
    [fell] = [f for f in found.fallthrough if f.engine == "queryspec"]
    assert fell.kind == ("compile" if specs[2] is UNREADABLE else "intent")


def test_one_that_holds_nothing_to_send_back_ends_as_before():
    found, readings = ended(IntentError("the model wrote nothing"), FULL)
    assert (found.engine, readings) == ("direct", 1)


def test_the_reading_after_it_is_held_to_what_the_question_says():
    """A condition of the question, dropped from the reading after one that was no spec, was
    answered without."""
    asked = f"{ASKED[:-1]}, of those over 300 of labour?"
    listed = FULL | {"stated": [{"quote": "over 300 of labour", "kind": "number", "value": 300}]}
    over = {"table": "yard.jobs", "column": "labour", "op": ">", "value": "300"}
    engine = Writes(NO_SPEC, listed, listed | {"filters": [over]})
    found = by_spec(engine, asked=asked)
    assert (found.status, len(engine.asked)) == ("answered", 3), found.message
    assert "over 300 of labour" in engine.told[1] and found.spec.filters[0].value == "300"


def test_and_to_the_definitions_this_conversation_holds():
    d = score()
    engine = Writes(NO_SPEC, by_customer(SWAPPED), by_customer({"definition": d.id}))
    found = asked_of_a_score(engine, d)
    assert rows(found) == [["c1", "6"], ["c2", "4"], ["c3", "5"]]
    assert len(engine.asked) == 3 and "[held.hand_written]" in engine.told[1]


def test_a_doubted_answer_is_written_again_after_it():
    later = PathAnswer(status="answered", sql="SELECT 1 AS n", columns=["n"], rows=[["1"]])
    for after, engine_of, verdicts in (
        (cost({"number": 5}), "queryspec", (False, True)),
        (NO_SPEC, "direct", (False, True)),
    ):
        engine = Writes(FULL, NO_SPEC, after)
        found = by_spec(
            engine,
            client=Reviews(*verdicts),
            check=True,
            later=[Path("direct", lambda *_: later)],
        )
        assert (found.status, found.engine, len(engine.asked)) == ("answered", engine_of, 3)


@pytest.mark.parametrize("via, answers", [("home", True), ("backup", False)])
def test_where_it_was_to_mend_the_one_before_it_the_next_keeps_the_relationship(via, answers):
    engine = Writes(
        readiness().model_dump(mode="json"), NO_SPEC, readiness(via).model_dump(mode="json")
    )
    found = ask_of_cabins(FIRST, None, engine=engine)
    assert len(engine.asked) == 3
    if answers:
        assert found.status == "answered", found.message
        assert by_label(found, "Heater status")[0] is not None
    else:
        assert (found.status, found.rows) == ("not_answerable", [])


def test_a_period_quoted_from_nowhere_is_still_told_so():
    """A follow-up of "that month": its first reading no spec, its second right but for the words
    of its period, which it was never told to quote, and the question was refused for them."""
    asked = f"{ASKED[:-1]} in March 2026?"
    march = {"start": "2026-03-01", "end": "2026-03-31"}
    of = {"column": {"table": "yard.jobs", "column": "opened"}}
    from test_empty_items import BOATS, changed, jobs

    known = changed(jobs(opened={"type": "date"}), BOATS)
    unquoted, quoted = (FULL | {"period": march | of | q} for q in ({}, {"quote": "March 2026"}))
    engine = Writes(NO_SPEC, unquoted, quoted)
    found = by_spec(engine, known=known, run=ran(known=known), asked=asked)
    assert (found.status, len(engine.asked)) == ("answered", 3), found.message
