"""A question back is read once more by its writer before the person is asked it (second_look):
with what is settled left out and what else is open put in, or answered in its place; as it was
where the second reading is neither, or answers by its own reading of a word it had asked about.
So is one the code asks of the words the writer guessed: answered in its place only by what the
writer was given, copied. Scripted models over synthetic tables; what a person is asked is read
off the answer."""

import json
import logging
from datetime import date

import pytest
from test_plan_roster import KNOWN, REGION, ROWS, SEEN, SHOPS
from test_plan_roster import spec as counted
from test_query_semantics import loaded
from test_requested_service import known
from trino_duckdb import to_duckdb

from core.analysis.athena import QueryResult
from core.prompts import text as prompt
from core.query.answer import answer
from core.query.assumed_words import READ_AS, READ_BY
from core.query.computed_terms import as_asked
from core.query.context import ModelBusy
from core.query.engines import ReplayEngine
from core.query.path import Path as LaterPath
from core.query.path import PathAnswer
from core.query.second_look import guessed_back, look_again, looked, stands
from core.query.spec import Clarification, QuerySpec
from core.stopping import Cancelled

QUESTION = "How many visits did the busy branches have, sorted?"
TODAY = date(2026, 4, 2)
ONLY_CHANGES = prompt("query/intent/only-changes")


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


def _ask(*replies, question=QUESTION, look=True, snapshot=KNOWN, script=Script, **more):
    model, steps, db = script(*replies), [], loaded(KNOWN, ROWS)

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
    # Told to say what changes in it, and why it does not answer each time it does not.
    assert text.startswith(f"{look_again()}\n\n{ONLY_CHANGES} Where it still does not answer")
    assert status == "success"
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


def test_the_first_stands_where_the_second_was_cut_at_its_limit():
    class Cut(Script):
        def converse(self, **request):
            stop = "tool_use" if not self.calls else "max_tokens"
            return super().converse(**request) | {"stopReason": stop}

    # An answer whole in its form, and cut all the same: what it left out, it does not say.
    found, model, _ = _ask(FIRST, _counted(), script=Cut)
    assert (found.status, found.message) == ("needs_clarification", ALONE)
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


SAYS = "A busy branch is one of the southern region."
TOLD = KNOWN.model_copy(
    update={
        "tables": [
            t.model_copy(
                update={
                    "columns": [
                        c.model_copy(update={"description": SAYS}) if c.name == "region" else c
                        for c in t.columns
                    ]
                }
            )
            if t.id == SHOPS.id
            else t
            for t in KNOWN.tables
        ]
    }
)
# An answer that rests on its writer's own reading of a word nothing defines: the code asks.
GUESS = _guessed("busy branches", needs_rule=True)
CODE_S = (
    "The knowledge does not define 'busy branches'. What do you mean by it? Please say which "
    "values, criteria or calculation it stands for."
)


def _by(meaning, word="busy branches", **more):
    """The same answer, saying what it reads the word by."""
    return _guessed(word, meaning=meaning, needs_rule=True) | more


def _asked_of_the_code(*replies, **more):
    return _ask(*replies, **{"snapshot": TOLD} | more)


def test_the_code_s_question_is_asked_as_its_writer_asks_it_once_it_has_seen_it():
    found, model, steps = _asked_of_the_code(GUESS, AGAIN)
    assert found.status == "needs_clarification" and found.message == WHOLE
    assert [w.term for w in found.clarification.also] == ["sorted"]
    text, status, given = model.told()
    # Its own answer, and what the person would have been asked of it.
    assert CODE_S in text and "{question}" not in text and "{{" not in text
    asked = guessed_back(Clarification(term="busy branches", question=CODE_S))
    assert text == f"{asked}\n\n{ONLY_CHANGES}"  # it answered: no word of why it does not
    assert status == "success" and given["answerable"] is True and given["assumed_terms"]
    assert steps == ["interpret"] and found.notes == [] and len(model.calls) == 2


def test_the_choices_the_code_would_offer_are_told_with_its_question():
    options = [{"label": "Region"}, {"label": "Kind"}]
    asking = Clarification.model_validate({"term": "x", "question": "Which?", "options": options})
    assert "Which?\nOptions: Region; Kind\n" in guessed_back(asking)


@pytest.mark.parametrize(
    "meaning",
    [
        f"«{SAYS}» So the branches of the south.",
        "«a  busy BRANCH is one of the southern region» so they are those of the south.",
        "«A busy branch is … the southern region.» So the south.",
        "Those of the south: «one of the southern region», and «A busy branch».",
        # What the person said of it, more than the word alone.
        "«visits did the busy branches have» asks for those with a visit.",
        # Letters written wide, as a model writing beside such a language does.
        "«\uff21 busy branch is one of the southern region»: those.",
    ],
)
def test_an_answer_that_copies_what_settles_the_word_is_given_and_says_so(meaning):
    found, model, _ = _asked_of_the_code(GUESS, _by(meaning), _by(f"«{SAYS}»"))
    assert found.status == "answered", found.message
    assert len(model.calls) == 3 and found.rows and found.tokens["input"] == 30
    # Asked the same twice: the second is not told of the first.
    assert model.calls[1]["messages"] == model.calls[2]["messages"]
    said = [n for n in found.notes if n.code in (READ_AS, READ_BY)]
    assert [(n.code, n.params) for n in said] == [
        (READ_BY, {"word": "busy branches", "meaning": meaning})
    ]


@pytest.mark.parametrize(
    ("second", "why"),
    [
        (GUESS, "copies nothing"),
        (_by("«» Those of the south."), "an empty copy"),
        (_by("«…» Those of the south."), "a copy of nothing"),
        (_by("«A busy branch has 3 visits or more.» So those."), "said nowhere"),
        (_by("«one of the southern regions»"), "another word"),
        (_by("«one of the south»"), "the start of a longer word"),
        (_by("«ranch is one of the southern region»"), "the end of a longer word"),
        (_by("«A busy branch … with 3 visits»"), "one of two parts said nowhere"),
        (_by("«busy branches» are the branches with visits."), "the word itself, as asked"),
        (_by("«Branches» of any kind."), "a part of the word, as asked"),
        (_by(f"«{SAYS}» and «three visits make one busy»"), "one of two copies said nowhere"),
        (_by("«A question asked back costs them a turn»"), "said by the call that asks it"),
        (_by("«You translate a business question into a QuerySpec»"), "said by its rules"),
        (_counted(), "the word left out unsaid"),
        (_by(f"«{SAYS}»", word="sorted"), "another word settled"),
        ({"answerable": False, "reason": "No column says it."}, "refusal"),
        ({"answerable": False, "refused_for": "data", "lacks": ["busy"]}, "refusal for data"),
        ("I would rather say it in words.", "no call"),
        (ModelBusy("busy"), "busy"),
    ],
)
def test_the_code_s_question_stands_where_nothing_given_settles_the_word(second, why):
    found, model, _ = _asked_of_the_code(GUESS, second)
    assert (found.status, found.message) == ("needs_clarification", CODE_S), why
    assert len(model.calls) == 2 and found.fallthrough == []


SETTLES = _by(f"«{SAYS}»")
# The same reading, of a calculation the spec's fields cannot say.
LEFT = {"answerable": False, "unsupported": "a list in one cell"}
LEFT_ON_A_GUESS = LEFT | {"assumed_terms": GUESS["assumed_terms"]}
LEFT_SETTLED = LEFT | {"assumed_terms": SETTLES["assumed_terms"]}


@pytest.mark.parametrize(
    ("replies", "status", "why"),
    [
        ((LEFT_ON_A_GUESS, LEFT_SETTLED, LEFT_SETTLED), "answered by sql", "settled twice"),
        ((GUESS, LEFT_SETTLED, LEFT_SETTLED), "answered by sql", "and found to be of no field"),
        ((LEFT_ON_A_GUESS, SETTLES, SETTLES), "answered", "settled, and of these fields"),
        ((LEFT_ON_A_GUESS, SETTLES, LEFT_SETTLED), "answered", "settled twice, each its way"),
        ((LEFT_ON_A_GUESS, LEFT_SETTLED, LEFT_ON_A_GUESS), "asked", "settled once"),
        ((LEFT_ON_A_GUESS, LEFT_ON_A_GUESS), "asked", "settles nothing"),
        ((LEFT_ON_A_GUESS, LEFT), "asked", "the word left out unsaid"),
    ],
)
def test_a_guess_of_a_question_left_to_another_path_is_settled_or_asked_alike(replies, status, why):
    asked_of = []

    def direct(question, _seen, _periods):
        asked_of.append(question)
        return PathAnswer(status="answered", sql="SELECT 1", columns=["n"], rows=[["1"]])

    found, model, _ = _asked_of_the_code(*replies, later=[LaterPath("direct", direct)])
    assert len(model.calls) == len(replies), why
    if status == "asked":
        assert (found.status, found.message) == ("needs_clarification", CODE_S), why
        assert asked_of == [] and found.fallthrough == []
        return
    assert found.status == "answered", (why, found.message)
    by_sql = status.endswith("sql")
    assert found.engine == ("direct" if by_sql else "queryspec") and len(asked_of) == by_sql


def _read_as(*columns, meaning=f"«{SAYS}»"):
    refers = [{"table": SHOPS.id, "column": name} | more for name, more in columns]
    return _by(meaning) | {
        "assumed_terms": [
            {"term": "busy branches", "meaning": meaning, "needs_rule": True, "refers": refers}
        ]
    }


@pytest.mark.parametrize(
    ("second", "asked", "why"),
    [
        (GUESS, CODE_S, "settles nothing the second time"),
        (_by("«A busy branch has 3 visits or more.»"), CODE_S, "copies what is said nowhere"),
        (AGAIN, WHOLE, "asks the second time"),
        ({"answerable": False, "reason": "No column says it."}, CODE_S, "refuses"),
        ("I would rather say it in words.", CODE_S, "no call"),
        (RuntimeError("the line dropped"), CODE_S, "transport"),
    ],
)
def test_an_answer_in_the_code_s_place_is_given_only_where_it_is_written_twice(second, asked, why):
    found, model, _ = _asked_of_the_code(GUESS, SETTLES, second)
    assert (found.status, found.message) == ("needs_clarification", asked), why
    assert len(model.calls) == 3 and found.fallthrough == [] and found.notes == []
    # Each call made is counted, one that failed told none.
    failed = isinstance(second, (str, Exception))
    assert found.tokens["input"] == (20 if failed else 30)


@pytest.mark.parametrize(
    ("one", "other", "alike"),
    [
        ([("region", {})], [("region", {})], True),
        ([("region", {})], [], True),
        ([], [("shop_id", {})], True),
        ([("region", {}), ("shop_id", {})], [("shop_id", {})], True),
        ([("region", {})], [("shop_id", {})], False),
        ([("region", {"values": ["south"]})], [("region", {"values": ["south"]})], True),
        ([("region", {"values": ["south"]})], [("region", {"values": ["north"]})], False),
        ([("region", {"values": ["south"]})], [("region", {})], False),
    ],
)
def test_two_answers_that_read_a_word_as_two_things_settle_neither(one, other, alike):
    first = _read_as(*one, meaning=f"«{SAYS}» First.")
    found, model, _ = _asked_of_the_code(GUESS, first, _read_as(*other))
    assert len(model.calls) == 3
    if alike:  # The first of them is given.
        assert found.status == "answered", found.message
        [said] = [n.params["meaning"] for n in found.notes if n.code == READ_BY]
        assert said.endswith("First.")
    else:
        assert found.message == CODE_S


def test_each_word_asked_is_read_as_one_thing_by_both_answers():
    def reads(**columns):
        said = {
            "busy branches": {"meaning": f"«{SAYS}»"},
            "sorted": {"meaning": "«region», the first of the letters first."},
            "visits": {"meaning": "Each row.", "needs_rule": False},
        }
        return _counted(
            assumed_terms=[
                {"term": word, "needs_rule": True} | more | {"refers": columns.get(word[:4], [])}
                for word, more in said.items()
            ]
        )

    both = _guesses("busy branches", "sorted")
    region, shop = ([{"table": SHOPS.id, "column": c}] for c in ("region", "shop_id"))
    # One of the two read as another column: neither is settled.
    found, _, _ = _asked_of_the_code(
        both, reads(busy=region, sort=region), reads(busy=region, sort=shop)
    )
    assert found.status == "needs_clarification"
    # What a word nobody asked about is read as is no part of it.
    found, _, _ = _asked_of_the_code(
        both, reads(busy=region, visi=region), reads(busy=region, visi=shop)
    )
    assert found.status == "answered", found.message
    found, _, _ = _asked_of_the_code(
        both, reads(busy=region, visi=shop), reads(busy=shop, visi=shop)
    )
    assert found.status == "needs_clarification"


def test_a_writer_s_own_question_is_answered_the_first_time_it_says_so():
    found, model, _ = _ask(FIRST, _counted(), AGAIN)
    assert found.status == "answered" and len(model.calls) == 2


def test_a_word_the_knowledge_itself_writes_is_a_copy_of_it():
    # "region" is the word asked and the column's own name: what the catalog calls so.
    second = _by("«region» of a branch.", word="region")
    found, _, _ = _asked_of_the_code(_guessed("region", needs_rule=True), second, second)
    assert found.status == "answered", found.message


def test_a_copy_of_what_is_said_over_two_lines_is_one_of_it():
    says = "A busy branch is\none of the southern region."
    lines = TOLD.model_copy(deep=True)
    [column] = [c for t in lines.tables if t.id == SHOPS.id for c in t.columns if c.description]
    column.description = says
    found, _, _ = _asked_of_the_code(GUESS, SETTLES, SETTLES, snapshot=lines)
    assert found.status == "answered", found.message


def test_a_word_shown_settled_is_not_asked_by_a_reading_after_it():
    # The second drops a number the question says, and is told so: the third reads the word
    # without copying it again.
    dropping = _by(f"«{SAYS}»", **STATED)
    keeping = _guessed("the busy branches", needs_rule=True) | STATED | KEPT
    found, model, _ = _asked_of_the_code(GUESS, dropping, dropping, keeping, question=TWICE)
    assert found.status == "answered", found.message
    assert len(model.calls) == 4 and found.rows == [["south", "2"]]
    assert [n.params["word"] for n in found.notes if n.code == READ_BY] == ["the busy branches"]


def test_the_review_is_not_told_how_the_writer_settled_a_word():
    # Whether the figures answer the question is judged by what they are, not by its word.
    right, second = {"answers": True}, _by(f"«{SAYS}» So mine.")
    found, model, _ = _asked_of_the_code(GUESS, second, second, right, check=True)
    assert found.status == "answered", found.message
    assert [n.code for n in found.notes if n.code in (READ_AS, READ_BY)] == [READ_BY]
    said = json.dumps(model.calls[-1]["messages"], ensure_ascii=False)
    assert len(model.calls) == 4 and "So mine" not in said


def _guesses(*words, **more):
    return _counted(
        assumed_terms=[{"term": w, "meaning": "Mine.", "needs_rule": True} for w in words]
    )


def test_a_second_question_keeps_each_word_the_code_asked():
    both = _guesses("busy branches", "sorted")
    # Neither named nor said: asked in the code's sentence too.
    found, _, _ = _asked_of_the_code(both, _asks("Which branches are busy?"))
    assert found.message == (
        "Which branches are busy? Please also clarify what you mean by 'sorted'."
    )
    assert [w.term for w in found.clarification.also] == ["sorted"]
    # Said in its text: named with it, and not asked twice.
    text = "Which branches are busy, and SORTED by what?"
    found, _, _ = _asked_of_the_code(both, _asks(text))
    assert found.message == text and [w.term for w in found.clarification.also] == ["sorted"]
    # What it writes beside a word in brackets is no part of what the text has to say.
    aside = _guesses("busy branches", "sorted (visits)")
    found, _, _ = _asked_of_the_code(aside, _asks(text))
    assert found.message == text
    # Named by it: nothing is added.
    found, _, _ = _asked_of_the_code(both, AGAIN)
    assert found.message == WHOLE and [w.term for w in found.clarification.also] == ["sorted"]
    # What it adds of its own is asked beside the word it left out.
    own = _asks("Which are busy? (1) The newest visits. Right?", {"term": "visits"})
    found, _, _ = _asked_of_the_code(both, own)
    assert [w.term for w in found.clarification.also] == ["visits", "sorted"]


def test_a_word_settled_is_left_out_of_a_second_question():
    both = _guesses("busy branches", "sorted")
    asks = _asks("Sorted by what?", term="sorted", reads_as="stored")
    settled = {"assumed_terms": [{"term": "busy branches", "meaning": f"«{SAYS}»"}]}
    found, _, _ = _asked_of_the_code(both, asks | settled)
    assert found.message == "Sorted by what?" and found.clarification.also == []
    # With nothing copied for it, it is asked.
    found, _, _ = _asked_of_the_code(both, asks)
    assert "'busy branches'" in found.message


def test_an_answer_that_settles_one_of_two_words_is_not_given():
    both = _guesses("busy branches", "sorted")
    half = _counted(
        assumed_terms=[
            {"term": "busy branches", "meaning": f"«{SAYS}»", "needs_rule": True},
            {"term": "sorted", "meaning": "By the visits.", "needs_rule": True},
        ]
    )
    found, model, _ = _asked_of_the_code(both, half)
    assert found.status == "needs_clarification" and len(model.calls) == 2
    assert "'busy branches', 'sorted'" in found.message


def test_a_choice_put_in_the_code_s_place_asks_the_words_it_leaves_out():
    options = [{"label": "The most first"}, {"label": "The fewest first"}]
    asks = _asks("In which order?", term="sorted", kind="choice", options=options)
    found, _, _ = _asked_of_the_code(GUESS, asks)
    assert found.clarification.kind == "term" and found.clarification.options == []
    assert found.message == (
        "In which order? Please also clarify what you mean by 'busy branches'. "
        "Options: The most first; The fewest first"
    )
    # One of the word the code asked is a choice still.
    asks = _asks("Which?", kind="choice", options=options)
    found, _, _ = _asked_of_the_code(GUESS, asks)
    assert found.clarification.kind == "choice" and len(found.clarification.options) == 2
    assert found.message == "Which?"


def test_numbers_to_pick_from_are_asked_alone_or_not_at_all():
    both = _guesses("busy branches", "sorted")
    mapping = _asks("How much does each count?", reads_as="mapping")
    found, _, _ = _asked_of_the_code(both, mapping)
    assert "'busy branches', 'sorted'" in found.message
    # Of the one word asked, they are asked in its place.
    found, _, _ = _asked_of_the_code(GUESS, mapping)
    assert found.message == "How much does each count?"


def test_a_reading_given_again_is_not_looked_at():
    class Once(ReplayEngine):
        def author(self, request):
            asked_for.append(request)
            return super().author(request)

    asked_for = []
    found, model, _ = _ask(AGAIN, engine=Once(QuerySpec.model_validate(FIRST)))
    assert found.message == ALONE and model.calls == [] and len(asked_for) == 1


def test_the_code_s_question_is_asked_at_once_where_none_is_to_look_at_it():
    found, model, _ = _asked_of_the_code(GUESS, look=False)
    assert found.message == CODE_S and len(model.calls) == 1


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


def test_a_computed_figure_s_columns_are_no_choices_of_its_question():
    options = [{"label": "Visits"}, {"label": "Shops"}]
    more = {"term": "sorted", "reads_as": "stored"}
    raw = _asks("How is the score computed?", more, reads_as="computed", options=options)
    asking = as_asked(QuerySpec.model_validate(raw), None, whole=True).clarify
    assert asking.question == "How is the score computed?" and asking.options == []


def test_the_choices_of_a_question_that_asks_more_are_said_in_its_text():
    options = [{"label": "Region: south", "refers": []}, {"label": "Region: north", "refers": []}]
    raw = _asks("Which are busy?", {"term": "sorted", "reads_as": "stored"}, options=options)
    asked = as_asked(QuerySpec.model_validate(raw), None, whole=True).clarify
    assert asked.options == []
    assert asked.question == "Which are busy? 보기: Region: south; Region: north"
    # One of them said and the other not: both are.
    raw = _asks("Which, region: south?", {"term": "sorted"}, options=options)
    half = as_asked(QuerySpec.model_validate(raw), None, whole=True).clarify
    assert half.question == "Which, region: south? 보기: Region: south; Region: north"
    # Said already, or offered beside it: not said again.
    text = "Which are busy, REGION: south or region: north?"
    raw = _asks(text, {"term": "sorted", "reads_as": "stored"}, options=options)
    assert as_asked(QuerySpec.model_validate(raw), None, whole=True).clarify.question == text
    raw = _asks("Which are busy?", options=options)
    alone = as_asked(QuerySpec.model_validate(raw), None, whole=True).clarify
    assert alone.question == "Which are busy?" and len(alone.options) == 2


def test_what_stands_is_told_by_the_second_reading_alone():
    first, again = QuerySpec.model_validate(FIRST), QuerySpec.model_validate(AGAIN)
    assert not stands(first, again)
    assert stands(first, QuerySpec(answerable=False, reason="No."))
    # What the data holds nothing of, each missing value named, is said and not asked about.
    missing = {"answerable": False, "refused_for": "data", "reason": "No cost is kept."}
    assert not stands(first, QuerySpec(**missing, lacks=["cost"]))
    assert stands(first, QuerySpec(**missing))
    assert stands(first, QuerySpec(answerable=False, refused_for="shape", lacks=["cost"]))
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
    _asked_of_the_code(GUESS, AGAIN)
    _asked_of_the_code(GUESS, SETTLES, SETTLES)
    _asked_of_the_code(GUESS, SETTLES, GUESS)
    _asked_of_the_code(GUESS, SETTLES, ModelBusy("busy"))
    by = {"assumed_terms": [{"term": "busy branches", "meaning": f"«{SAYS}»"}]}
    _asked_of_the_code(_guesses("busy branches", "sorted"), _asks("How?", term="sorted") | by)
    said = [r.getMessage() for r in caplog.records if r.name == "core.query.second_look"]
    assert said == [
        "clarify.looked outcome=asked calls=1 asked=1 again=2",
        "clarify.looked outcome=answered calls=1 asked=1 again=0",
        "clarify.looked outcome=kept calls=1 asked=1 again=0",
        "clarify.look_failed error=ModelBusy calls=1",
        "clarify.looked outcome=asked calls=1 asked=1 again=2 guessed=1 settled=0",
        "clarify.looked outcome=answered calls=2 asked=1 again=0 guessed=1 settled=1",
        "clarify.looked outcome=kept calls=2 asked=1 again=0 guessed=1 settled=0",
        "clarify.look_failed error=ModelBusy calls=2",
        "clarify.looked outcome=kept calls=1 asked=1 again=0 guessed=1 settled=0",
        "clarify.looked outcome=asked calls=1 asked=2 again=1 guessed=1 settled=1",
    ]
    assert looked.__module__ == "core.query.second_look"
