"""A question changing an answer that was computed with a document's definition by id is
read with that definition, though it says no word of it (definition_choice.referred,
QuestionRunner.read_with): the spec it changes holds the id alone. And what an answer was
read with is recorded so, for a confirmed case to be held to (definitions_read.read_with)."""

import json
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from application.questions.conversation_state import with_documents
from application.questions.question_store import update
from application.questions.verified_examples import Current, definitions_changed
from core.analysis.athena import QueryResult
from core.knowledge.document_definitions import DocumentDefinition, read_unread
from core.knowledge.model import TermKnowledge
from core.query.definition_choice import document_terms, referred, used_definition_notes
from core.query.document_held import document_id
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import column, snapshot, table
from test_spend_on_any_exit import world
from test_verified_examples import kept

BOOKS = "c.books"
CATALOG = snapshot(
    [
        table(
            BOOKS,
            [
                column("market", "string", "code", values=["A", "B"]),
                column("biddepth", "double", "measure"),
                column("askdepth", "double", "measure"),
            ],
        )
    ]
)
WORD = "Order Book Imbalance Ratio"
FORMULA = f"{WORD} = \\frac{{biddepth - askdepth}}{{biddepth + askdepth}}"
RATIO = DocumentDefinition(
    word=WORD,
    meaning=f"{WORD} is the bid depth less the ask depth over both.",
    kind="metric",
    document_id="kb",
    document_name="crypto.txt",
    candidate_id="c1",
    formula=FORMULA,
    citations=["document:kb#analysis-1/segment-0"],
)
ID = document_id("kb", WORD)


def known(*definitions: DocumentDefinition):
    shot = CATALOG.model_copy()
    shot._document_definitions = read_unread(CATALOG, definitions or (RATIO,))
    return shot


def by_market(**top) -> dict:
    return {
        "answerable": True,
        "measures": [
            {
                "table": BOOKS,
                "aggregation": "avg",
                "expression": {"definition": ID},
                "label": "imbalance",
            }
        ],
        "dimensions": [{"table": BOOKS, "column": "market", "label": "market"}],
        **top,
    }


def asked_twice(first: str, second: str, shot):
    """The second question's answer in one conversation, and what its writer was sent."""

    def factory(source, consume, max_scanned_bytes=None, *, stop=None, **options):
        return lambda sql: QueryResult(["market", "x"], [["A", "0.5"]], 0, ("varchar", "double"))

    runner, questions, question = world(factory)
    runner.snapshot = lambda *_: shot
    model = FakeModel(by_market())
    runner.model_client = lambda: model
    update(questions, "p", question.id, lambda q: q.model_copy(update={"question": first}))
    runner.run({"project_id": "p", "question_id": question.id})
    before = questions.get("p", question.id)
    assert before.answer is not None and before.answer.status == "answered", before
    model.calls.clear()
    model.spec = by_market(top={"n": 1, "measure": 0})
    later = {"id": "q-2", "question": second, "asked_at": question.asked_at + timedelta(minutes=1)}
    questions.put(question.model_copy(update=later))
    runner.run({"project_id": "p", "question_id": "q-2"})
    return before, questions.get("p", "q-2"), json.dumps(model.calls, ensure_ascii=False)


FIRST = f"Average {WORD} by market?"
CHANGE = "Only the first market, please."


def test_a_follow_up_saying_no_word_of_it_is_written_and_computed_with_the_definition():
    before, after, sent = asked_twice(FIRST, CHANGE, known())
    assert after.answer is not None and after.answer.status == "answered", after
    assert ID in sent and "bid depth less the ask depth" in sent
    assert '"biddepth" - ' in after.answer.sql and after.answer.spec.top.n == 1
    # Said to be the document's, once, as in the answer it changes.
    for answer in (before.answer, after.answer):
        used = [n.params["word"] for n in answer.notes if n.code.endswith("definition_used")]
        assert used == [WORD]
    # What it was read with is what the answer it changes was.
    assert after.answer.document_definitions == before.answer.document_definitions
    assert list(after.answer.document_definitions) == ["kb#c1"]


def test_a_follow_up_of_an_answer_by_no_definition_is_read_as_before():
    plain = by_market()
    plain["measures"][0]["expression"] = {"column": {"table": BOOKS, "column": "biddepth"}}
    spec = QuerySpec.model_validate(plain)
    shot = known()
    assert referred(shot, spec) == [] and referred(shot, None) == []
    assert with_documents(shot, CHANGE, prior=spec) == with_documents(shot, CHANGE)
    assert document_terms(shot, CHANGE) == [] and used_definition_notes(shot, CHANGE, spec) == []


def test_a_word_the_person_has_since_defined_is_theirs():
    shot = known()
    spec = QuerySpec.model_validate(by_market())
    assert [d.word for d in referred(shot, spec)] == [WORD]
    mine = TermKnowledge(
        term=WORD,
        meaning="the bid depth alone",
        source="conversation",
        added_by="reader",
        added_at=CATALOG.created_at,
    )
    theirs = shot.model_copy(update={"terms": [mine]})
    theirs._document_definitions = shot._document_definitions
    assert referred(theirs, spec) == []


AGAIN = RATIO.model_copy(
    update={
        "meaning": "A book of no depth is left out.",
        "formula": "",
        "candidate_id": "c2",
    }
)
OTHER = AGAIN.model_copy(update={"citations": ["document:kb#analysis-1/segment-9"]})


@pytest.mark.parametrize(("second", "read"), [(AGAIN, 1), (OTHER, 0)])
def test_of_a_word_stated_twice_a_follow_up_is_read_with_what_its_question_was(second, read):
    """One passage's two sentences are one definition, two passages' are none: for the
    question saying the word and for the one changing its answer alike."""
    shot = known(RATIO, second)
    spec = QuerySpec.model_validate(by_market())
    said = document_terms(shot, FIRST)
    also = document_terms(shot, CHANGE, referred(shot, spec))
    assert len(said) == len(also) == read
    assert [t.meaning for t in said] == [t.meaning for t in also]
    if read:
        assert RATIO.meaning in also[0].meaning and AGAIN.meaning in also[0].meaning


def test_a_confirmed_follow_up_is_shown_only_while_the_definition_says_what_it_said():
    _, after, _ = asked_twice(FIRST, CHANGE, known())
    case = kept(after, CATALOG)
    assert definitions_changed(case, Current(CATALOG, read_unread(CATALOG, [RATIO]))) == ("", ())
    now = RATIO.model_copy(update={"formula": FORMULA.replace("+", "-")})
    why, keys = definitions_changed(case, Current(CATALOG, read_unread(CATALOG, [now])))
    assert (why, keys) == ("definition_changed", ("kb#c1",))
