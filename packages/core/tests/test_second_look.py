"""A question back is read once more by its writer before the person is asked it (second_look):
with what is settled left out and what else is open put in, or answered in its place; as it was
where the second reading is neither, or answers by its own reading of a word it had asked about.
Scripted models over synthetic tables; what a person is asked is read off the answer."""

import json
import logging
from datetime import date

import pytest
from test_plan_roster import KNOWN, REGION, ROWS, SEEN
from test_plan_roster import spec as counted
from test_query_semantics import loaded
from test_requested_service import known
from trino_duckdb import to_duckdb

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.computed_terms import as_asked
from core.query.context import ModelBusy
from core.query.second_look import look_again, looked, stands
from core.query.spec import QuerySpec
from core.stopping import Cancelled

QUESTION = "How many visits did the busy branches have, sorted?"
TODAY = date(2026, 4, 2)


def _asks(question, *also, term="busy branches", reads_as="condition", **more):
    asking = {"kind": "term", "term": term, "question": question, "reads_as": reads_as}
    return {
        "answerable": False,
        "clarify": asking | {"options": [], "also": list(also)} | more,
    }


ALONE = "Which branches are busy?"
WHOLE = "Which branches are busy? (1) I would sort by the visits, the most first. Is that right?"
FIRST = _asks(ALONE)
AGAIN = _asks(WHOLE, {"term": "sorted", "reads_as": "stored"})


def _counted(**more):
    """The visits of each region, as a writer's call says it."""
    return json.loads(counted([SEEN], [REGION], period=None).model_dump_json()) | more


def _guessed(word, **more):
    return _counted(assumed_terms=[{"term": word, "meaning": "All of them."} | more])


class Script:
    """A writer giving each of `replies` in turn, one raised where it is an error."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def converse(self, **request):
        self.calls.append(request)
        said = self.replies.pop(0)
        if isinstance(said, BaseException):
            raise said
        content = [{"text": said}] if isinstance(said, str) else [{"toolUse": {"input": said}}]
        return {
            "output": {"message": {"content": content}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }

    def told(self):
        """What the newest call was told of the call before it: its result, how it ended, and
        the input it is the result of."""
        *_, call, result = self.calls[-1]["messages"]
        given = result["content"][0]["toolResult"]
        return (
            given["content"][0]["text"],
            given["status"],
            call["content"][0]["toolUse"]["input"],
        )


def _ask(*replies, question=QUESTION, look=True, snapshot=KNOWN, **more):
    model, steps, db = Script(*replies), [], loaded(KNOWN, ROWS)

    def run_sql(_table, sql, *checked, **options):
        read = db.execute(to_duckdb(sql))
        rows = [[None if v is None else str(v) for v in r] for r in read.fetchall()]
        return QueryResult([c[0] for c in read.description], rows, 0)

    given = {"client": model, "model_id": "m", "run_sql": run_sql, "today": TODAY, "later": ()}
    given |= {"look_again": look, "on_step": steps.append} | more
    return answer(question, snapshot, **given), model, steps


def test_the_writer_reads_its_question_back_once_more_and_the_person_is_asked_the_second():
    found, model, steps = _ask(FIRST, AGAIN)
    assert found.status == "needs_clarification"
    assert found.message == found.clarification.question == WHOLE
    assert [w.term for w in found.clarification.also] == ["sorted"]
    assert len(model.calls) == 2
    text, status, given = model.told()
    # Its own call, and the call's result: no error of it.
    assert text == str(look_again()) and status == "success"
    assert given["clarify"]["question"] == ALONE and given["answerable"] is False
    # The person waits on one reading: no retry is said, nothing is noted, both are counted.
    assert steps == ["interpret"] and found.notes == []
    assert found.tokens["input"] == 20 and found.tokens["output"] == 10


def test_it_is_looked_at_once_whatever_the_second_asks():
    found, model, _ = _ask(FIRST, _asks("Which are busy, and in what order?"))
    assert found.message == "Which are busy, and in what order?"
    assert len(model.calls) == 2


def test_a_question_back_is_asked_at_once_where_none_is_to_look_at_it():
    found, model, _ = _ask(FIRST, look=False)
    assert found.message == ALONE and len(model.calls) == 1


def test_a_question_that_needed_no_asking_is_answered():
    found, model, _ = _ask(FIRST, _counted())
    assert found.status == "answered", found.message
    assert found.engine == "queryspec" and found.rows
    assert len(model.calls) == 2
    assert not [n for n in found.notes if n.code.startswith("answer.retried")]


@pytest.mark.parametrize(
    ("second", "why"),
    [
        (_guessed("busy branches"), "guess"),
        (_guessed("the BUSY  branches"), "guess"),
        (_guessed("busy", needs_rule=False), "guess"),
        ({"answerable": False, "reason": "No column says which are busy."}, "refusal"),
        ({"answerable": False, "unsupported": "a loop"}, "shape"),
        ("I would rather say it in words.", "no call"),
        ({"answerable": True, "measures": "?"}, "not in shape"),
        (ModelBusy("busy"), "busy"),
        (RuntimeError("the line dropped"), "transport"),
    ],
)
def test_the_first_stands_where_the_second_is_neither_or_a_guess_of_the_word(second, why):
    found, model, _ = _ask(FIRST, second)
    assert (found.status, found.message) == ("needs_clarification", ALONE), why
    assert found.fallthrough == [] and len(model.calls) == 2


def test_a_word_it_did_not_ask_about_may_be_its_own_reading():
    found, _, _ = _ask(FIRST, _guessed("visits", needs_rule=False))
    assert found.status == "answered", found.message


def test_the_tokens_of_a_second_reading_not_taken_are_counted():
    found, _, _ = _ask(FIRST, {"answerable": False, "reason": "No."})
    assert found.message == ALONE and found.tokens["input"] == 20


def test_a_person_who_stops_the_question_stops_the_second_reading():
    with pytest.raises(Cancelled):
        _ask(FIRST, Cancelled())


TWICE = "How many visits did the busy branches with at least 2 visits have?"
STATED = {"stated": [{"kind": "number", "quote": "at least 2 visits", "value": 2, "op": ">="}]}
KEPT = {"compare": [{"measure": 0, "op": ">=", "value": 2}]}


def test_an_answer_in_its_place_is_checked_as_a_first_reading_is():
    # It drops a number the question says: sent back for it once, as any first reading is.
    dropping, keeping = _counted(**STATED), _counted(**STATED, **KEPT)
    found, model, steps = _ask(FIRST, dropping, keeping, question=TWICE)
    assert found.status == "answered", found.message
    assert len(model.calls) == 3 and steps[:2] == ["interpret", "retry"]
    text, status, given = model.told()
    assert status == "error" and "at least 2 visits" in text
    assert given["measures"] and found.rows == [["south", "2"]]


def test_it_takes_no_other_check_s_turn():
    # An answer in its place over days the question does not say is told so and written again
    # once, as a first reading is.
    march = {"start": "2026-03-01", "end": "2026-03-31"}
    found, model, steps = _ask(FIRST, _counted(period=march), _counted())
    assert found.status == "answered", found.message
    assert len(model.calls) == 3 and steps[:2] == ["interpret", "retry"]


def test_a_question_back_naming_a_relationship_is_looked_at_too():
    # A reading that chose between relationships is not written again, but to mend a part of
    # it (AttemptState.can_read); the second look at its question is no other reading.
    region = json.loads(REGION.model_dump_json()) | {"via": ["one the knowledge does not hold"]}
    found, model, _ = _ask(FIRST | {"dimensions": [region]}, AGAIN)
    assert found.message == WHOLE and len(model.calls) == 2


def test_all_the_words_asked_and_all_added_are_asked_together():
    asked = [{"term": f"word {i}", "reads_as": "stored"} for i in range(1, 5)]
    added = [{"term": f"added {i}", "reads_as": "stored"} for i in range(1, 4)]
    found, _, _ = _ask(_asks(ALONE, *asked), _asks(WHOLE, *asked, *added))
    assert [w.term for w in found.clarification.also] == [w["term"] for w in (*asked, *added)]


def test_a_question_back_given_after_a_reading_sent_back_is_looked_at_too():
    found, model, steps = _ask(_counted(**STATED), FIRST, AGAIN, question=TWICE)
    assert found.message == WHOLE and len(model.calls) == 3
    assert steps == ["interpret", "retry"]


def test_a_service_asked_for_in_the_writer_s_place_is_not_looked_at():
    # Its word is one figure in each of two services: which service is the code's to ask.
    services = known()
    held = [{"table": f"d.{name}", "column": "state"} for name in ("alpha", "bravo")]
    options = [{"label": r["table"], "refers": [r]} for r in held]
    asking = _asks("Which metric?", term="정책 성공률", reads_as="stored", options=options)
    found, model, _ = _ask(asking, question="정책 성공률은?", snapshot=services)
    assert found.status == "needs_clarification" and len(model.calls) == 1
    assert [o.label for o in found.clarification.options] == ["Alpha", "Bravo"]


def test_the_code_s_own_question_is_not_looked_at():
    # A word read by a rule nobody gave is asked back by the code, in its own words.
    found, model, _ = _ask(_guessed("busy branches", needs_rule=True))
    assert found.status == "needs_clarification" and len(model.calls) == 1


def test_the_second_question_stands_as_written_though_its_text_leaves_a_word_out():
    raw = _asks(WHOLE, {"term": "the order of the branches", "reads_as": "stored"})
    asked = QuerySpec.model_validate(raw)
    assert as_asked(asked, None, whole=True).clarify.question == WHOLE
    assert "the order of the branches" in as_asked(asked, None).clarify.question
    # A computed figure is offered no columns, its writer's own question kept.
    columns = [{"label": "Visits", "refers": []}] * 2
    raw = _asks("How is it computed, for example per day?", reads_as="computed", options=columns)
    second = as_asked(QuerySpec.model_validate(raw), None, whole=True).clarify
    assert second.options == [] and second.question == "How is it computed, for example per day?"
    # One with no text of its own is asked in the code's words, second look or not.
    raw = _asks("", reads_as="computed")
    assert as_asked(QuerySpec.model_validate(raw), None, whole=True).clarify.question


def test_what_stands_is_told_by_the_second_reading_alone():
    first, again = QuerySpec.model_validate(FIRST), QuerySpec.model_validate(AGAIN)
    assert not stands(first, again)
    assert stands(first, QuerySpec(answerable=False, reason="No."))
    also = QuerySpec.model_validate(AGAIN)
    by_name = QuerySpec.model_validate(_guessed("sorted"))
    assert stands(also, by_name) and not stands(first, by_name)
    assert not stands(first, QuerySpec.model_validate(_guessed(" ")))


def test_the_outcome_is_logged_by_its_kind_and_never_by_its_words(caplog):
    caplog.set_level(logging.INFO, logger="core.query.second_look")
    _ask(FIRST, AGAIN)
    _ask(FIRST, _counted())
    _ask(FIRST, {"answerable": False, "reason": "No."})
    _ask(FIRST, ModelBusy("busy"))
    said = [r.getMessage() for r in caplog.records if r.name == "core.query.second_look"]
    assert said == [
        "clarify.looked outcome=asked asked=1 again=2",
        "clarify.looked outcome=answered asked=1 again=0",
        "clarify.looked outcome=kept asked=1 again=0",
        "clarify.look_failed error=ModelBusy",
    ]
    assert looked.__module__ == "core.query.second_look"
