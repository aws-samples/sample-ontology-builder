"""What a later turn of a conversation is read on: the answer shown before it (its SQL, its
columns, as its path wrote it) and the words defined in the turns before it, read as told,
never asked again, nor held to its reading as its own replies are (told_earlier).
Synthetic conversation only."""

from datetime import UTC, datetime, timedelta

import pytest

from application.analysis.analysis import Stop
from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from application.projects.source_store import InMemorySourceRepository
from application.questions.conversation_state import previous_of
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import (
    InMemoryQuestionRepository,
    KnowledgeAdded,
    Question,
    TermAnswer,
)
from application.questions.question_terms import TermLearning
from application.questions.scoped_sql import Billed
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.query.answer import Answer
from core.query.explored import Explored, Held, Learned, Premise
from core.query.firewall import EVERYTHING
from core.query.spec import (
    Clarification,
    Condition,
    Dimension,
    GivenColumn,
    GivenIn,
    Measure,
    Option,
    QuerySpec,
)

AT = datetime(2026, 9, 30, tzinfo=UTC)


def turn(i: int, **update) -> Question:
    fields = {
        "id": f"q{i}",
        "project_id": "p",
        "conversation_id": "c",
        "question": f"question {i}",
        "asked_by": "alice",
        "asked_at": AT + timedelta(minutes=i),
        "status": "answered",
    }
    return Question(**(fields | update))


def answered(i: int, sql: str, engine: str = "direct", **update) -> Question:
    return turn(
        i,
        answer=Answer(
            question=f"question {i}",
            status="answered",
            engine=engine,
            sql=sql,
            columns=["a"],
            knowledge_version=1,
            **({"source": "SELECT ?a {}"} if engine == "ontop" else {}),
        ),
        **update,
    )


def test_a_presented_month_is_edited_from_its_sql_while_legacy_time_specs_remain_editable():
    from core.query.previous_answer import following, payload

    spec = QuerySpec(
        answerable=True,
        dimensions=[
            Dimension(table="dw.bookings", column="booked", time_grain="month", label="Month")
        ],
    )
    raw = 'SELECT CAST(booked AS DATE) AS "d0" FROM dw.bookings'
    formatted = (
        'SELECT SUBSTR(CAST(CAST(booked AS DATE) AS VARCHAR), 1, 7) AS "d0" FROM dw.bookings'
    )
    next_turn = turn(2)
    for sql in (raw, formatted):
        first = turn(
            1,
            answer=Answer(
                question="q",
                status="answered",
                knowledge_version=1,
                columns=["Month"],
                engine="queryspec",
                spec=spec,
                written=None,
                sql=sql,
            ),
        )
        prev = previous_of([first, next_turn], next_turn)
        assert prev is not None and first.answer is not None and first.answer.spec == spec
        with following(prev):
            prior = payload("spec")["previous_answer"]
        if sql == formatted:
            assert prev.spec is None and "SUBSTR" in prior["sql"] and "spec" not in prior
        else:
            assert prev.spec == spec and prior["spec"]["dimensions"][0]["time_grain"] == "month"


def test_a_month_presented_after_its_figure_is_edited_from_its_sql_too():
    """The columns follow the order the question lists them (display_outputs.requested)."""
    spec = QuerySpec(
        answerable=True,
        dimensions=[
            Dimension(table="dw.bookings", column="booked", time_grain="month", label="Month")
        ],
        measures=[Measure(table="dw.bookings", aggregation="count", label="Bookings")],
    )
    month = "CAST(DATE_TRUNC('MONTH', booked) AS DATE)"
    next_turn = turn(2)
    for shown, kept in ((month, spec), (f"SUBSTR(CAST({month} AS VARCHAR), 1, 7)", None)):
        first = turn(
            1,
            answer=Answer(
                question="q",
                status="answered",
                knowledge_version=1,
                columns=["Bookings", "Month"],
                engine="queryspec",
                spec=spec,
                sql=f'SELECT COUNT(*) AS "m0", {shown} AS "d0" FROM dw.bookings GROUP BY 2',
            ),
        )
        before = previous_of([first, next_turn], next_turn)
        assert before is not None and before.columns == ("Bookings", "Month")
        assert before.spec == kept


def test_the_spec_it_edits_is_the_one_its_writer_wrote_in_whatever_unit_its_figures_were_given():
    """The code gave the takings in dollars by what a document says: its writer is shown none of
    that, and nothing of an edit is held to it; the number of cents it compares stays."""
    till = GivenColumn(table="shop.till", column="taken")
    turn_ = GivenIn(columns=[till], op="/", by=100)
    taken = Measure(table="shop.till", aggregation="sum", column="taken", label="Taken")
    ranges = Dimension(table="shop.till", column="taken", label="Size", bins=[10])
    large = Condition(table="shop.till", column="taken", op=">", value="50000")
    wrote = QuerySpec(answerable=True, measures=[taken], dimensions=[ranges], filters=[large])
    given = wrote.model_copy(
        update={
            "measures": [taken.model_copy(update={"given_in": [turn_]})],
            "dimensions": [ranges.model_copy(update={"given_in": turn_})],
        }
    )
    first = turn(
        1,
        answer=Answer(
            question="q",
            status="answered",
            knowledge_version=1,
            columns=["Size", "Taken"],
            engine="queryspec",
            spec=given,
            sql='SELECT 1 AS "d0", 2 AS "m0" FROM shop.till',
        ),
    )
    next_turn = turn(2)
    before = previous_of([first, next_turn], next_turn)
    assert before is not None and before.spec == wrote
    assert first.answer is not None and first.answer.spec == given


def test_the_last_answer_shown_is_the_base_as_its_path_wrote_it():
    first = answered(1, "SELECT 1 AS a", engine="ontop")
    refused = turn(2, status="not_answerable")
    asked = turn(3)
    found = previous_of([first, refused, asked], asked)
    assert found is not None
    assert (found.engine, found.sql, found.columns) == ("ontop", "SELECT 1 AS a", ("a",))
    assert found.sparql == "SELECT ?a {}" and found.spec is None


def test_what_an_answers_sql_rests_on_goes_with_it():
    first, asked = answered(1, "SELECT 1 AS a"), turn(2)
    plain = previous_of([first, asked], asked)
    assert plain is not None and (plain.learned, plain.rests_on) == ((), ())

    assert first.answer is not None
    first.answer.explored = Explored(
        knowledge_version=1,
        learned=[Learned(look=1, fact="orders are paid in parts", kind="observed")],
        rests_on=[Held(said="two parts at most", check="SELECT TRUE AS ok", holds=True)],
    )
    found = previous_of([first, asked], asked)
    assert found is not None and found.learned == ("orders are paid in parts",)
    # What it rests on and how to check it: never that it held.
    assert found.rests_on == (Premise(said="two parts at most", check="SELECT TRUE AS ok"),)


def test_no_base_from_another_asker_a_part_an_agent_or_a_later_turn():
    asked = turn(3)
    others = [
        answered(1, "SELECT 1", asked_by="bob"),
        answered(2, "SELECT 2", parent_id="q0"),
        answered(4, "SELECT 4"),
        answered(0, "SELECT 0", agent_turn_id="t"),
    ]
    assert previous_of([*others, asked], asked) is None
    assert previous_of([answered(1, "SELECT 1"), asked], asked) is not None


class Learning(TermLearning):
    def __init__(self, turns: list[Question]) -> None:
        by_id = {q.id: q for q in turns}

        class Store:
            def get(self, project_id: str, question_id: str) -> Question | None:
                return by_id.get(question_id)

        self.questions = Store()  # type: ignore[assignment]


def asked_back(i: int, kind: str, options: list[Option] | None = None) -> Question:
    return turn(
        i,
        status="clarified",
        answer=Answer(
            question=f"question {i}",
            status="needs_clarification",
            clarification=Clarification(
                kind=kind, term="FSI", question="What is FSI?", options=options or []
            ),
            knowledge_version=1,
        ),
    )


def snapshot() -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=AT,
        analysis_runs=[],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )


def test_a_word_told_in_an_earlier_turn_is_read_as_told():
    asking = asked_back(1, "term")
    told = answered(
        2,
        "SELECT 1",
        question="question 1",
        term_answer=TermAnswer(question_id="q1", text="FSI is assets over debts"),
        applied_answer=KnowledgeAdded(term="FSI", meaning="assets over debts"),
    )
    follow = turn(3)
    turns = [asking, told, follow]
    known, words = Learning(turns)._told(follow, snapshot(), turns, set())
    assert [(t.term, t.meaning) for t in words] == [("FSI", "assets over debts")]
    assert any(t.term == "FSI" for t in known.terms)
    # A word this question's own split already holds is its own.
    _, kept = Learning(turns)._told(follow, snapshot(), turns, {"FSI"})
    assert kept == []


def test_a_pick_of_a_choice_is_that_question_s_value_not_a_definition():
    asking = asked_back(1, "choice", [Option(label="a"), Option(label="b")])
    picked = answered(
        2, "SELECT 1", question="question 1", term_answer=TermAnswer(question_id="q1", option=0)
    )
    follow = turn(3)
    turns = [asking, picked, follow]
    _, words = Learning(turns)._told(follow, snapshot(), turns, set())
    assert words == []


def test_the_words_told_in_a_turn_before_it_are_passed_on_as_told_earlier(monkeypatch):
    # FSI told in reply to the first question; SSF in reply to what the follow-up itself
    # asked back. Both are in hand; only FSI is told earlier: read with, while SSF, its
    # own, is held to its reading (told_parts.spec_unheld).
    ssf = Clarification(kind="term", term="SSF", question="What is SSF?")
    turns = [
        asked_back(1, "term"),
        answered(
            2,
            "SELECT 1",
            question="question 1",
            term_answer=TermAnswer(question_id="q1", text="FSI is assets over debts"),
            applied_answer=KnowledgeAdded(term="FSI", meaning="assets over debts"),
        ),
        turn(
            3,
            status="clarified",
            answer=Answer(
                question="question 3",
                status="needs_clarification",
                clarification=ssf,
                knowledge_version=1,
            ),
        ),
        turn(
            4,
            question="question 3",
            status="running",
            term_answer=TermAnswer(question_id="q3", text="SSF is load over 100"),
        ),
    ]
    store = InMemoryQuestionRepository()
    for question in turns:
        store.put(question)
    runner = QuestionRunner(
        store,
        InMemoryKnowledgeRepository(),
        InMemoryArtifactStore(),
        InMemorySourceRepository(),
        "unused",
        model_client=lambda: None,
        query_factory=lambda *_: None,
        translate=lambda *_: {"sql": "SELECT 1"},
    )
    own = TermKnowledge(
        term="SSF",
        meaning="load over 100",
        source="conversation:c",
        added_by="alice",
        added_at=AT,
    )
    monkeypatch.setattr(runner, "snapshot", lambda *_: snapshot())
    monkeypatch.setattr(runner, "relations", lambda *_: lambda name: name)
    monkeypatch.setattr(runner, "_learn", lambda _q, shot, _a: (shot, own, [own]))
    calls = []

    def ask(*_args, **options):
        calls.append(options)
        return answered(4, "SELECT 1").answer

    monkeypatch.setattr(runner, "ask", ask)
    runner._answered(turns[3], EVERYTHING, None, Stop("p", "q4", lambda: False), Billed())
    [options] = calls
    # Each with the question it answers, whichever turn asked it.
    assert {w["term"]: w["replies_to"] for w in options["answered"]} == {
        "FSI": "What is FSI?",
        "SSF": "What is SSF?",
    }
    assert options["told_earlier"] == ["FSI"]


@pytest.mark.parametrize(
    ("before", "asked"),
    [
        ("direct", ["direct", "ontop"]),
        ("ontop", ["ontop", "direct"]),
        ("queryspec", ["ontop", "direct"]),
        (None, ["ontop", "direct"]),
    ],
)
def test_the_path_that_wrote_the_answer_before_it_is_asked_first_to_edit_it(
    monkeypatch, before, asked
):
    """As the question is run, not of the paths alone: read before the answer they edit was in
    hand, the order was the same after every answer, and the edit of an SQL waited on a SPARQL."""
    store = InMemoryQuestionRepository()
    turns = [*([answered(1, "SELECT 1", before)] if before else []), turn(2, status="running")]
    for question in turns:
        store.put(question)
    runner = QuestionRunner(
        store,
        InMemoryKnowledgeRepository(),
        InMemoryArtifactStore(),
        InMemorySourceRepository(),
        "unused",
        model_client=lambda: None,
        query_factory=lambda *_: None,
        translate=lambda *_: {"sql": "SELECT 1"},
        direct=True,
    )
    monkeypatch.setattr(runner, "snapshot", lambda *_: snapshot())
    monkeypatch.setattr(runner, "relations", lambda *_: lambda name: name)
    calls = []

    def ask(*_args, **options):
        calls.append([path.engine for path in options["later"]])
        return answered(2, "SELECT 1").answer

    monkeypatch.setattr(runner, "ask", ask)
    runner._answered(turns[-1], EVERYTHING, None, Stop("p", "q2", lambda: False), Billed())
    assert calls == [asked]


def test_only_the_askers_visible_free_reply_can_name_an_output():
    from application.questions.conversation_state import entity_replies
    from application.questions.question_store import TermAnswer

    prior = turn(1)
    reply = TermAnswer(question_id=prior.id, text="Show the associated station.")
    now = turn(2, term_answer=reply)
    assert entity_replies([prior, now], now, [(now, prior)]) == [reply.text]
    for invalid in [
        prior.model_copy(update={"asked_by": "bob"}),
        prior.model_copy(update={"conversation_id": "other"}),
        prior.model_copy(update={"project_id": "other"}),
        prior.model_copy(update={"withheld": "source.access"}),
        prior.model_copy(update={"agent_turn_id": "robot"}),
        prior.model_copy(update={"parent_id": "part"}),
    ]:
        assert not entity_replies([invalid, now], now, [(now, invalid)])
    choice = now.model_copy(update={"term_answer": reply.model_copy(update={"option": 0})})
    assert not entity_replies([prior, choice], choice, [(choice, prior)])
    assert not entity_replies([now], now, [(now, prior)])


def test_an_additive_follow_up_uses_visible_output_corrections_in_order():
    from application.questions.question_store import TermAnswer

    original = turn(1, question="Show the associated station.", status="needs_clarification")
    restricted = answered(
        2,
        "SELECT 1",
        question=original.question,
        term_answer=TermAnswer(question_id=original.id, text="Return only the station ID."),
    )
    intermediate = answered(3, "SELECT 1", question="Also show counts.")
    followup = turn(4, question="Also show active days.")
    context = previous_of([original, restricted, intermediate, followup], followup)
    assert context and context.display_words == (
        original.question,
        "Return only the station ID.",
        intermediate.question,
    )
    different = turn(5, question="Which station has the greatest capacity?")
    context = previous_of([original, restricted, intermediate, different], different)
    assert context and not context.display_words
    withheld = original.model_copy(update={"withheld": "source.access"})
    context = previous_of([withheld, restricted, intermediate, followup], followup)
    assert context and "Return only the station ID." not in context.display_words
