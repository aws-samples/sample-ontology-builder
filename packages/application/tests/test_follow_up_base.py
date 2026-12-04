"""What a later turn of a conversation is read on: the answer shown before it (its SQL, its
columns, as its path wrote it) and the words defined in the turns before it, read as told,
never asked again. Synthetic conversation only."""

from datetime import UTC, datetime, timedelta

from application.questions.conversation_state import previous_of
from application.questions.question_store import KnowledgeAdded, Question, TermAnswer
from application.questions.question_terms import TermLearning
from core.knowledge.model import KnowledgeSnapshot
from core.query.answer import Answer
from core.query.spec import Clarification, Option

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


def test_the_last_answer_shown_is_the_base_as_its_path_wrote_it():
    first = answered(1, "SELECT 1 AS a", engine="ontop")
    refused = turn(2, status="not_answerable")
    asked = turn(3)
    found = previous_of([first, refused, asked], asked)
    assert found is not None
    assert (found.engine, found.sql, found.columns) == ("ontop", "SELECT 1 AS a", ("a",))
    assert found.sparql == "SELECT ?a {}" and found.spec is None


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
