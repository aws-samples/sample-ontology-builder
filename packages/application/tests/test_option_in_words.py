"""An option of a question back answered in words ("the second one, and only this year's"): whoever
reads the reply, and whoever answers with it, is given what was offered. One it takes is as good
as picked, here and in the questions after it."""

import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from application.knowledge.evaluation_runner import _engine_answer, _Spent
from application.questions.question_store import TermAnswer
from application.questions.question_terms import answered_words
from application.questions.scoped_sql import Billed
from core.query.answer import answer
from core.query.engines import Authored
from core.query.spec import QuerySpec
from core.query.told_parts import in_hand

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_conversation_chosen import turn
from test_join_choices import COUNTED, PARCELS, POSTED, post
from test_offered_options import HEAVY, LANGUAGES, heavy, read
from test_query_semantics import column, on_duck, snapshot, table
from test_relationship_in_words import Reader, Talk
from test_selected_metric_reply import two_named_alike

LEAST = ("4", "7", "9")  # the kilos of each option
COUNTS = ("4", "2", "1")  # and how many parcels are of it


class Heeds:
    """A writer that keeps the rows of the option it is told a reply took, and asks the same again
    where it is told of none."""

    name = "scripted"

    def __init__(self, language):
        self.language, self.asked = language, []

    def author(self, request):
        self.asked.append(request)
        spec = QuerySpec(answerable=False, clarify=heavy(self.language))
        told = "".join(word["meaning"] for word in request.answered or ()).casefold()
        for (name, _), least in zip(HEAVY[self.language]["options"], LEAST, strict=True):
            if name.casefold() in told:
                kept = {"table": PARCELS, "column": "kilos", "op": ">=", "value": least}
                given = {"answerable": True, "measures": [COUNTED], "filters": [kept]}
                spec = QuerySpec.model_validate(given)
        return Authored(spec, {"input": 1, "output": 1})


class Heavy(Talk):
    """The heavy parcels counted, once it has been asked back which those are."""

    def __init__(self, language, *places, direct=False):
        super().__init__(language, reader=Reader(*places), direct=direct)
        self.question, self.writer = f"{HEAVY[language]['word']}?", Heeds(language)
        self.told = None
        assert self.turn().status == "needs_clarification"

    def _by_sql(self, question, seen, periods):
        self.told = [definition.payload() for definition in in_hand(seen)]
        return super()._by_sql(question, seen, periods)


@pytest.mark.parametrize("said", [0, 1, 2, 3])
@pytest.mark.parametrize("language", LANGUAGES)
def test_an_option_taken_in_words_is_the_one_the_question_is_answered_by(language, said):
    talk, reply = Heavy(language, 1, direct=True), HEAVY[language]["replies"][said]
    found = talk.turn({"text": reply})
    assert (found.status, found.engine, found.rows) == ("answered", "queryspec", [[COUNTS[1]]])
    # Read once and written once more: no path that knows only "the second one".
    assert (len(talk.reader.heard), len(talk.writer.asked), talk.sql) == (1, 2, [])
    kept, name = talk.last["applied_answer"].meaning, HEAVY[language]["options"][1][0]
    assert kept == f"As they said.\n[② {name}]\n«{reply}»"
    [told] = talk.writer.asked[-1].answered
    assert told["meaning"] == kept and "offered" not in told
    assert Heavy(language).turn({"option": 1}).rows == found.rows


@pytest.mark.parametrize("language", LANGUAGES)
def test_an_option_s_whole_name_is_that_one_clicked(language):
    talk, clicked, name = Heavy(language), Heavy(language), HEAVY[language]["options"][1][0]
    found = talk.turn({"text": f" {name}. "})
    assert found.rows == clicked.turn({"option": 1}).rows == [[COUNTS[1]]]
    assert talk.reader.heard == []
    assert talk.last["applied_answer"].meaning == clicked.last["applied_answer"].meaning == name


@pytest.mark.parametrize("language", LANGUAGES)
def test_who_answers_a_reply_that_takes_none_is_told_what_was_offered(language):
    talk, reply = Heavy(language, None, direct=True), HEAVY[language]["none"]
    assert talk.turn({"text": reply}).engine == "direct"
    offered = [f"{name}: {of_it}" for name, of_it in HEAVY[language]["options"]]
    [word], [told] = talk.writer.asked[-1].answered, talk.told
    assert word["offered"] == told["offered"] == offered
    # Of one clicked, the option alone is told.
    clicked = Heavy(language)
    clicked.turn({"option": 1})
    assert "offered" not in clicked.writer.asked[-1].answered[0]


def test_what_was_offered_is_told_only_of_a_question_back_the_asker_may_still_see():
    """Its options may be the words of a document they may open no more (answer_scope)."""
    asked, reply = turn("q1", 0, kind="term"), HEAVY["en"]["none"]
    asked.answer.clarification = heavy()
    term, _ = read(heavy(), reply, {"meaning": "Those gold clients got."})
    again = turn("q2", 1, reply=TermAnswer(question_id="q1", text=reply))

    def told(*turns, chain=((again, asked),), before=()):
        [word] = answered_words([term], [*chain], before, turns)
        return len(word.get("offered", ()))

    assert told(asked, again) == told(asked, again, chain=(), before=[(again, asked)]) == 3
    assert told(asked.model_copy(update={"withheld": "scope"}), again) == 0
    assert told(asked.model_copy(update={"answer": None}), again) == 0
    assert told(again) == told() == 0
    # Clicked, or answered so since: the last reply says which.
    clicked = turn("q2", 1, reply=TermAnswer(question_id="q1", option=1))
    assert told(asked, clicked, chain=[(clicked, asked)]) == 0
    assert told(asked, again, chain=[(clicked, asked)], before=[(again, asked)]) == 0


SOLD = "shop.orders"
MONTHS = {
    "ko": ("7월 주문은 몇 건이야?", "8월은?"),
    "en": ("How many orders in July?", "And in August?"),
    "ja": ("7月の注文は何件ですか", "8月は"),
}


class Monthly:
    """A writer that writes the month a question says, July but where it is `after`, and no year."""

    name = "scripted"

    def __init__(self, after):
        self.after = after

    def author(self, request):
        given = {
            "answerable": True,
            "measures": [{"table": SOLD, "aggregation": "count", "label": "Orders"}],
            "period_relative": {"relative": "named", "month": 7 + (request.question == self.after)},
        }
        return Authored(QuerySpec.model_validate(given), {"input": 1, "output": 1})


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_year_taken_in_words_is_that_of_the_questions_after_it_too(language):
    """The code asks which July, and is told "the second one": no month after it is asked again."""
    orders = table(
        SOLD,
        [column("id", "string", "identifier"), column("sold_on", "date", "time", label="Sold")],
        key_columns=["id"], key_verified=True, label="Orders",
    )  # fmt: skip
    days = {"earliest_date": "2011-03-01", "newest_date": "2013-12-31"}
    known = snapshot([orders.model_copy(update=days)], [])
    sold = ["2011-07-02", "2012-07-03", "2012-07-09", "2012-08-01", "2013-07-01", "2013-08-02"]
    run = on_duck(known, {SOLD: [(str(i), day) for i, day in enumerate(sold)]})
    for reply, heard in (({"option": 1}, 0), ({"text": HEAVY[language]["replies"][0]}, 1)):
        talk = Talk(language, reader=Reader(1), run=run, known=known)
        talk.question, after = MONTHS[language]
        talk.writer = Monthly(after)
        assert talk.turn().status == "needs_clarification"
        assert talk.turn(reply).rows == [["2"]]
        talk.question = after
        found = talk.turn()
        assert (found.status, found.rows, len(talk.reader.heard)) == ("answered", [["1"]], heard)


@pytest.mark.parametrize(
    ("language", "reply"),
    [("ko", "첫 번째로 하고 소수 한 자리까지"), ("en", "The first one, to one decimal")],
)
def test_a_metric_picked_in_words_is_not_asked_of_again(language, reply):
    known, question, by_avg, _ = two_named_alike(language)
    ran = on_duck(known, {known.tables[0].id: [(20.0,), (30.0,)]})
    talk = Talk(language, by_avg, reader=Reader(0), direct=True, run=ran, known=known)
    talk.question = question
    assert talk.turn().clarification.kind == "choice"
    found = talk.turn({"text": reply})
    assert (found.status, found.engine, found.rows) == ("answered", "queryspec", [["25.0"]])


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_case_s_replies_are_read_with_what_was_offered_as_a_person_s_are(language):
    known, said = post(language), HEAVY[language]
    for place, reply in ((1, said["replies"][0]), (None, said["none"])):
        reader, writer = Reader(place), Heeds(language)

        def ask(_project, text, snapshot, writer=writer, **options):
            return answer(
                text, snapshot, client=None, model_id="unused", engine=writer,
                run_sql=on_duck(known, POSTED), today=date(2026, 11, 5), check=False,
                answered=options["answered"], later=(),
            )  # fmt: skip

        runner = SimpleNamespace(
            ask=ask, later=lambda *_args, **_options: [], split_questions=False, evidence=None,
            model_client=lambda reader=reader: reader, model_id="unused",
        )  # fmt: skip
        run = SimpleNamespace(project_id="p", id="run", requested_by="u", changes=[])
        case = SimpleNamespace(question=f"{said['word']}?", replies=[reply])
        control = SimpleNamespace(check=lambda *_: None, stop=None)
        today = SimpleNamespace(today=date(2026, 11, 5))
        found, _known, _mode = _engine_answer(
            runner, run, case, known, today, control, Billed(), False, _Spent()
        )
        assert len(reader.heard[0]["offered"]) == 3
        told = writer.asked[-1].answered[0]
        if place is None:
            assert (found.status, len(told["offered"])) == ("needs_clarification", 3)
        else:
            assert (found.rows, "offered" in told) == ([[COUNTS[1]]], False)
