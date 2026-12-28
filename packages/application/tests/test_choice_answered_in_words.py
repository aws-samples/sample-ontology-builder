"""A choice answered in the person's own words that the QuerySpec asks again is read by the
model's SQL with those words told, not ended (BIRD-Interact s2f/s2g: a figure choice
answered with a definition of the person's own was asked again, then ended "the choice you
already made could not be applied"). A choice picked from the options, or asked again by
that path too, still ends so: never a third time.

Synthetic tables only."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from application.analysis.analysis import Stop
from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from application.projects.source_store import InMemorySourceRepository
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import InMemoryQuestionRepository, Question, TermAnswer
from application.questions.scoped_sql import Billed
from core.knowledge.model import TermKnowledge, TermRef
from core.query.answer import Answer
from core.query.asked_words import asked
from core.query.firewall import EVERYTHING
from core.query.previous_answer import previous_answer
from core.query.spec import Clarification, Option

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_query_semantics import column, snapshot, table

QUESTION = "Show each plant's maintenance cost efficiency."
WORDS = "The maintenance, cleaning and replacement costs added up per plant, over its capacity."
KNOWN = snapshot(
    [
        table(
            "dw.maintenance",
            [
                column("plant_id", "string", "identifier"),
                column("maint_cost", "double", "measure"),
                column("clean_cost", "double", "measure"),
            ],
        )
    ]
)
CHOICE = Clarification(
    kind="choice",
    term="maintenance cost",
    question="Which figure do you mean by 'maintenance cost'?",
    options=[
        Option(label="Maintenance cost", refers=[TermRef(table="dw.maintenance", column=c)])
        for c in ("maint_cost", "clean_cost")
    ],
)


def _asking() -> Answer:
    return Answer(
        question=QUESTION,
        status="needs_clarification",
        clarification=CHOICE,
        message=CHOICE.question,
        knowledge_version=KNOWN.version,
    )


ANSWERED = Answer(
    question=QUESTION,
    status="answered",
    engine="direct",
    sql="SELECT 1 AS n",
    columns=["n"],
    rows=[["1"]],
    knowledge_version=KNOWN.version,
    tokens={"input": 2},
)


def _run(monkeypatch, reply: TermAnswer, after_aside: Answer, *, direct: bool = True):
    now = datetime.now(UTC)
    before = Question(
        id="first",
        project_id="p",
        conversation_id="c",
        question=QUESTION,
        asked_by="member",
        asked_at=now,
        status="clarified",
        answer=_asking(),
    )
    current = Question(
        id="reply",
        project_id="p",
        conversation_id="c",
        question=QUESTION,
        asked_by="member",
        asked_at=now + timedelta(seconds=1),
        status="running",
        term_answer=reply,
        response_language="en",
    )
    store = InMemoryQuestionRepository()
    store.put(before)
    store.put(current)
    runner = QuestionRunner(
        store,
        InMemoryKnowledgeRepository(),
        InMemoryArtifactStore(),
        InMemorySourceRepository(),
        "unused",
        model_client=lambda: None,
        query_factory=lambda *_: None,
        translate=lambda *_: {"sql": "SELECT 1"},
        direct=direct,
    )
    term = TermKnowledge(
        term=CHOICE.term,
        meaning=reply.text or "Maintenance cost",
        source="conversation:c",
        added_by="member",
        added_at=now,
    )
    monkeypatch.setattr(runner, "snapshot", lambda *_: KNOWN)
    monkeypatch.setattr(runner, "relations", lambda *_: lambda name: name)
    monkeypatch.setattr(runner, "_learn", lambda _q, shot, _a: (shot, term, [term]))
    calls = []

    def execute(_project, _text, _snapshot, *_args, **options):
        calls.append({**options, "previous_answer": previous_answer()})
        if options.get("spec_aside"):
            return after_aside
        return _asking().model_copy(update={"tokens": {"input": 3}})

    monkeypatch.setattr(runner, "ask", execute)
    result = runner._answered(
        current, EVERYTHING, None, Stop("p", current.id, lambda: False), Billed()
    )
    return result, calls


def test_a_choice_answered_in_words_and_asked_again_is_read_by_the_model_s_sql(monkeypatch):
    result, calls = _run(monkeypatch, TermAnswer(question_id="first", text=WORDS), ANSWERED)
    assert result["status"] == "answered"
    assert result["answer"].engine == "direct"
    # Asked first as ever, every path; then the QuerySpec set aside, the model's SQL alone,
    # with the words as the term they told.
    assert [bool(c.get("spec_aside")) for c in calls] == [False, True]
    assert [p.engine for p in calls[0]["later"]] == ["ontop", "direct"]
    assert [p.engine for p in calls[1]["later"]] == ["direct"]
    assert {"term": CHOICE.term, "meaning": WORDS}.items() <= calls[1]["answered"][0].items()
    # What both readings spent is the answer's.
    assert result["answer"].tokens == {"input": 5}


def test_a_choice_the_model_s_sql_asks_again_too_ends_as_not_applied(monkeypatch):
    result, calls = _run(monkeypatch, TermAnswer(question_id="first", text=WORDS), _asking())
    assert len(calls) == 2
    assert result["status"] == "not_answerable"
    assert result["answer"].clarification is None
    assert result["answer"].message == asked("choice_repeated", options="", language="en")


def test_a_choice_picked_from_the_options_and_asked_again_ends_as_not_applied(monkeypatch):
    for reply, direct in (
        (TermAnswer(question_id="first", option=0), True),
        (TermAnswer(question_id="first", text=WORDS), False),
    ):
        result, calls = _run(monkeypatch, reply, ANSWERED, direct=direct)
        assert len(calls) == 1, reply
        assert result["status"] == "not_answerable"
        assert result["answer"].message == asked("choice_repeated", options="", language="en")


def test_the_answer_before_stays_the_answer_when_a_choice_asked_again_is_read_again(monkeypatch):
    # The reading set aside reads the answer shown before it as the first reading did: none
    # here (the turn before only asked back), never the question asked back in its place
    # (2026-12-06 s2u/s2v solar_2: it was, and the follow-up crashed on its tables).
    result, calls = _run(monkeypatch, TermAnswer(question_id="first", text=WORDS), ANSWERED)
    assert result["status"] == "answered"
    assert [c["previous_answer"] for c in calls] == [None, None]


def test_metric_picked_belongs_to_one_visible_question_and_saved_spec():
    from application.questions.conversation_state import metric_reply_of
    from core.query.offered_options import means
    from core.query.spec import QuerySpec
    from core.query.told_parts import beside

    now = datetime.now(UTC)
    spec = QuerySpec(answerable=False, clarify=CHOICE)
    parent = Question(
        id="parent",
        project_id="p",
        conversation_id="c",
        question=QUESTION,
        asked_by="tester",
        asked_at=now,
        status="clarified",
        answer=_asking().model_copy(update={"spec": spec}),
    )
    current = parent.model_copy(
        update={
            "id": "again",
            "status": "running",
            "answer": None,
            "term_answer": TermAnswer(question_id=parent.id, option=0),
        }
    )
    assert metric_reply_of([parent], current, KNOWN) == (CHOICE, CHOICE.options[0])
    # Taken in words, as they were just read.
    said = "The second one"
    words = current.model_copy(update={"term_answer": TermAnswer(question_id=parent.id, text=said)})
    read = TermKnowledge(
        term=CHOICE.term, meaning=beside("It.", said, [(2, means(CHOICE.options[1]))]),
        source="conversation:c", added_by="tester", added_at=now,
    )  # fmt: skip
    assert metric_reply_of([parent], words, KNOWN, read) == (CHOICE, CHOICE.options[1])
    none = read.model_copy(update={"meaning": beside("Neither.", said)})
    assert metric_reply_of([parent], words, KNOWN, none) is None
    for change in (
        {"question": "How about other plants?"},
        {"asked_by": "another-user"},
        {"project_id": "elsewhere"},
        {"conversation_id": "other"},
        {"withheld": "scope"},
        {"cancel_requested": True},
        {"answer": _asking()},
    ):
        assert metric_reply_of([parent.model_copy(update=change)], current, KNOWN) is None
    assert (
        metric_reply_of([parent], current, KNOWN.model_copy(update={"version": KNOWN.version + 1}))
        is None
    )
    for reply in (
        None,
        TermAnswer(question_id="parent", text="use my definition"),
        TermAnswer(question_id="parent", option=9),
    ):
        assert (
            metric_reply_of([parent], current.model_copy(update={"term_answer": reply}), KNOWN)
            is None
        )
