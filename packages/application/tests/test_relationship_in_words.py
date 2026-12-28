"""A relationship asked back and answered in words ("the second one, and ...") is the one the
question is then computed by: read once, never asked again, whatever else the reply says. The
question is written again with those words, where one clicked, or named by its whole name, is
resumed as it was. A reply that takes none is read as any other."""

import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from application.analysis.analysis import Stop
from application.artifacts import InMemoryArtifactStore
from application.knowledge.evaluation_runner import _engine_answer, _Spent
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from application.projects.source_store import InMemorySourceRepository
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import InMemoryQuestionRepository, Question, TermAnswer
from application.questions.scoped_sql import Billed
from core.query.answer import answer
from core.query.firewall import EVERYTHING, visible
from core.query.path import Path as LaterPath
from core.query.path import PathAnswer

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_chosen_relationship import OF_A_PARCEL, counted_with
from test_join_choices import (
    CLIENTS,
    COUNTED,
    POSTED,
    SAID,
    SCANNED,
    SCANS,
    by_country,
    of_gold,
    post,
)
from test_left_empty_told import Writes
from test_query_semantics import on_duck

TODAY = date(2026, 11, 5)
WAYS = ("receiver", "sender")  # as they are offered
REPLIES = {
    # The place it is at, its number, and what a reply says beside it.
    "ko": ["두 번째로", "2번으로 해 주세요", "두 번째로 하고, 많은 순서로 보여 줘"],
    "en": ["the second one", "Number 2 please", "The second one, and show the biggest first"],
    "ja": ["2つ目で", "2番でお願いします", "2つ目で、多い順に見せて"],
}
NONE = {
    "ko": "둘 다 아니고 대신 낸 사람이야",
    "en": "Neither, I mean who paid for it",
    "ja": "どちらでもなく、支払った人です",
}


class Reader:
    """The model a reply is read by: it takes the option at `place` of those it is given, or
    none."""

    def __init__(self, *places):
        self.places, self.heard = [*places], []

    def converse(self, **request):
        given = json.loads(request["messages"][0]["content"][0]["text"])
        self.heard.append(given)
        place = self.places.pop(0)
        draft = {"meaning": "As they said."}
        if place is not None and (offered := given.get("offered")):
            draft["agreed"] = offered[place]
        call = {"toolUseId": "r", "name": "record_term", "input": draft}
        return {
            "stopReason": "tool_use",
            "output": {"message": {"role": "assistant", "content": [{"toolUse": call}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


class Talk:
    """One question and the replies to what it asks back, each as the runner answers it: its
    writer writes `specs` in turn; `direct`, the model's SQL behind it."""

    scope = EVERYTHING  # what its asker may see as it is asked

    def __init__(self, language="en", *specs, reader=None, direct=False, run=None, known=None):
        self.known, self.question = known or post(language), SAID[language][3]
        self.writer, self.reader = Writes(*specs), reader or Reader()
        self.sql, self.run = [], run or on_duck(self.known, POSTED)
        self.store = InMemoryQuestionRepository()
        self.runner = QuestionRunner(
            self.store,
            InMemoryKnowledgeRepository(),
            InMemoryArtifactStore(),
            InMemorySourceRepository(),
            "unused",
            model_client=lambda: self.reader,
            query_factory=lambda *_: None,
            translate=lambda *_: {"sql": "SELECT 1"},
            direct=direct,
        )
        self.runner.snapshot = lambda *_: visible(self.known, self.scope)
        self.runner.relations = lambda *_: lambda name: name
        later = [LaterPath("direct", self._by_sql)] if direct else []
        self.runner.later = lambda *_args, **_options: later
        self.runner.ask = self._ask
        self.at, self.turns, self.asides = datetime.now(UTC), 0, []
        self.last = None

    def _by_sql(self, _question, seen, _periods):
        self.sql.append([term.meaning for term in seen.terms])  # what it is told of the words
        return PathAnswer(status="answered", sql="SELECT 9 AS n", columns=["n"], rows=[["9"]])

    def _ask(self, _project, text, snapshot, *_args, **options):
        self.asides.append(bool(options.get("spec_aside")))
        kept = ("answered", "chosen", "later", "spec_aside", "told_earlier", "response_language")
        return answer(
            text,
            snapshot,
            client=None,
            model_id="unused",
            engine=options.get("engine") or self.writer,
            run_sql=self.run,
            today=TODAY,
            check=False,
            **{name: options[name] for name in kept if name in options},
        )

    def turn(self, reply=None):
        """The question asked, or answered again with `reply` to what it asked back last."""
        self.turns += 1
        asked = Question(
            id=f"q{self.turns}",
            project_id="p",
            conversation_id="c",
            question=self.question,
            asked_by="u",
            asked_at=self.at + timedelta(seconds=self.turns),
            status="running",
            term_answer=TermAnswer(question_id=f"q{self.turns - 1}", **reply) if reply else None,
        )
        self.store.put(asked)
        made = self.runner._answered(
            asked, self.scope, None, Stop("p", asked.id, lambda: False), Billed()
        )
        self.store.put(self.store.get("p", asked.id).model_copy(update=made))
        self.last = made
        return made["answer"]

    def options(self):
        return [option.label for option in self.last["answer"].clarification.options]


@pytest.mark.parametrize("said", [0, 1, 2])
@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_a_relationship_taken_in_words_is_the_one_it_is_computed_by(language, said):
    spec, reply = by_country(None), REPLIES[language][said]
    talk = Talk(language, spec, reader=Reader(1), direct=True)
    assert talk.turn().status == "needs_clarification"
    name = talk.options()[1]
    found = talk.turn({"text": reply})
    clicked = Talk(language, spec)
    clicked.turn()
    assert found.status == "answered"
    assert found.rows == clicked.turn({"option": 1}).rows
    assert [n.code for n in found.notes] == ["join.selected"]
    # Read once and written once more; no path that joins as it likes.
    assert (len(talk.reader.heard), len(talk.writer.asked), talk.sql) == (1, 2, [])
    # What is kept of it, and what its writer is told: the one taken, with their words.
    assert talk.last["applied_answer"].meaning == f"{name}\n«{reply}»"
    [told] = talk.writer.asked[-1].answered
    assert told["meaning"] == f"{name}\n«{reply}»"
    assert talk.last["answer"].spec.dimensions[0].via == [WAYS[1]]


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_one_named_by_its_whole_name_is_as_clicked(language):
    talk = Talk(language, of_gold(country=SAID[language][1]), direct=True)
    talk.turn()
    name, written = talk.options()[1], len(talk.writer.asked)
    found = talk.turn({"text": f" {name.replace(' · ', '・')} "})
    clicked = Talk(language, of_gold(country=SAID[language][1]))
    clicked.turn()
    assert found.status == "answered"
    assert found.model_dump(exclude={"elapsed_ms"}) == clicked.turn({"option": 1}).model_dump(
        exclude={"elapsed_ms"}
    )
    # No model reads it, and no word is learned of it.
    assert (talk.reader.heard, len(talk.writer.asked)) == ([], written)
    assert talk.last["applied_answer"] is None


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_a_reply_that_takes_none_is_left_to_the_model_s_sql_as_before(language):
    talk = Talk(language, by_country(None), reader=Reader(None), direct=True)
    talk.turn()
    found = talk.turn({"text": NONE[language]})
    assert (found.status, found.engine) == ("answered", "direct")
    assert talk.asides == [False, False, True]
    assert talk.last["applied_answer"].meaning == f"As they said.\n«{NONE[language]}»"


def test_two_relationships_of_one_question_are_each_kept():
    """The country of the client who sent it, and of the one it went to: asked one at a time."""
    both = by_country(None, None)
    by_hand = [["JP", "KR", "1"], ["KR", "US", "2"], ["US", "JP", "2"], ["US", "US", "1"]]
    for replies in (
        [{"text": REPLIES["en"][2]}, {"text": "the first one, please"}],
        [{"option": 1}, {"text": "the first one, please"}],
        [{"text": REPLIES["en"][2]}, {"option": 0}],
        [{"text": "Parcels · Sender → Clients"}, {"text": "the first one, please"}],
    ):
        places = [1, 0] if replies[0].get("text") == REPLIES["en"][2] else [0]
        talk = Talk("en", both, reader=Reader(*places))
        asked = [talk.turn().clarification.term]
        asked.append(talk.turn(replies[0]).clarification.term)
        found = talk.turn(replies[1])
        assert asked == ["Country", "Other country"]
        assert (found.status, sorted(found.rows)) == ("answered", by_hand), replies
        # Each reply in words is read when it is given, and never again.
        assert len(talk.reader.heard) == sum("the" in r.get("text", "").lower() for r in replies)


def broken(*_args, **_options):
    raise RuntimeError("the engine did not run it")


def test_one_whose_query_does_not_run_is_read_by_the_model_s_sql_told_which():
    talk = Talk("en", by_country(None), reader=Reader(1), direct=True, run=broken)
    talk.turn()
    name = talk.options()[1]
    found = talk.turn({"text": REPLIES["en"][0]})
    assert (found.status, found.engine) == ("answered", "direct")
    assert talk.sql == [[f"{name}\n«{REPLIES['en'][0]}»"]]
    # Not one clicked, nor named: that path is told nothing of it.
    for reply in ({"option": 1}, {"text": name}):
        talk = Talk("en", by_country(None), direct=True, run=broken)
        talk.turn()
        assert talk.turn(reply).status == "not_answerable"
        assert talk.sql == []


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_the_rows_of_another_table_counted_beside_are_read_by_it_too(language):
    """The parcels by country and their scans, each kept by a client of its own: both are by the
    parcel's sender, and no other path is asked."""
    known = counted_with(OF_A_PARCEL, (SCANS, "keeper", CLIENTS, "keeper"))
    spec = by_country(None, measures=[COUNTED, SCANNED])
    talk = Talk(language, spec, reader=Reader(1), direct=True, known=known)
    talk.turn()
    found = talk.turn({"text": REPLIES[language][0]})
    assert (found.status, found.engine, talk.sql) == ("answered", "queryspec", [])
    assert found.rows == [["US", "3", "5"], ["KR", "2", "3"], ["JP", "1", "1"]]


def test_one_named_that_is_another_since_is_read_again_and_one_clicked_is_refused():
    from application.refusals import Refused

    def changed(talk):
        [first, *rest] = [j for j in talk.known.joins if j.id == "sender"] + [
            j for j in talk.known.joins if j.id != "sender"
        ]
        first = first.model_copy(update={"parent_conditions": [("grade", "gold")]})
        talk.known = talk.known.model_copy(update={"joins": [first, *rest]})

    talk = Talk("en", by_country(None), reader=Reader(None))
    talk.turn()
    name = talk.options()[1]
    changed(talk)
    assert talk.turn({"text": name}).status == "needs_clarification"
    talk = Talk("en", by_country(None))
    talk.turn()
    changed(talk)
    with pytest.raises(Refused):
        talk.turn({"option": 1})


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_a_case_s_replies_take_a_relationship_as_a_person_s_do(language):
    """An evaluation answers what its case is asked back in the case's words."""
    known, reader = post(language), Reader(1)
    writer = Writes(by_country(None))

    def ask(_project, text, snapshot, **options):
        return answer(
            text, snapshot, client=None, model_id="unused", engine=writer,
            run_sql=on_duck(known, POSTED), today=TODAY, check=False,
            answered=options["answered"], later=(),
        )  # fmt: skip

    runner = SimpleNamespace(
        ask=ask, later=lambda *_args, **_options: [], split_questions=False, evidence=None,
        model_client=lambda: reader, model_id="unused",
    )  # fmt: skip
    run = SimpleNamespace(project_id="p", id="run", requested_by="u", changes=[])
    case = SimpleNamespace(question=SAID[language][3], replies=[REPLIES[language][2]])
    control = SimpleNamespace(check=lambda *_: None, stop=None)
    found, _known, _mode = _engine_answer(
        runner, run, case, known, SimpleNamespace(today=TODAY), control, Billed(), False, _Spent()
    )
    assert (found.status, len(writer.asked)) == ("answered", 2)
    assert found.spec.dimensions[0].via == [WAYS[1]]
