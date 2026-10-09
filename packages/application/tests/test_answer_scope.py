"""What a stored answer read, held to its reader's scope as it is now (answer_scope): by
the tables its SQL and its comparison's SQL read and the columns they name, compared as
the firewall compares them; an answer that cannot be read is withheld from a member kept
to part of the data, and a withheld question is never written."""

from datetime import UTC, datetime

import pytest

from application.questions.answer_scope import NARROWED, within_scope
from application.questions.conversation_state import history_of
from application.questions.question_store import (
    InMemoryQuestionRepository,
    OntopRun,
    Question,
    stored_json,
)
from core.documents.evidence import DocumentEvidence
from core.query.answer import Answer
from core.query.firewall import EVERYTHING, DataScope

ASKED = datetime(2026, 10, 1, tzinfo=UTC)
SALES = "dw.sales"


def answered(sql: str, **fields) -> Question:
    return Question(
        id="question-1",
        project_id="p",
        conversation_id="c",
        question="매출",
        asked_by="vera",
        asked_at=ASKED,
        status="answered",
        answer=Answer(
            question="매출",
            status="answered",
            sql=sql,
            columns=["n"],
            rows=[["4242"]],
            knowledge_version=1,
            **fields,
        ),
    )


def kept_to(*tables: str, denied: tuple[str, ...] = (), no_star: tuple[str, ...] = ()) -> DataScope:
    return DataScope(
        tables=frozenset(tables), denied_columns=frozenset(denied), no_star=frozenset(no_star)
    )


def test_a_reader_of_all_the_data_is_served_the_question_as_it_is():
    question = answered("SELECT x FROM dw.secret")
    assert within_scope(question, EVERYTHING) is question


@pytest.mark.parametrize(
    ("sql", "scope", "shown"),
    [
        (f"SELECT sum(amount) FROM {SALES}", kept_to(SALES), True),
        # The firewall's comparison: without regard to case.
        ('SELECT sum(amount) FROM "DW"."Sales"', kept_to(SALES), True),
        (f"SELECT sum(amount) FROM {SALES}", kept_to(), False),
        (f"SELECT s.amount FROM {SALES} s JOIN dw.users u ON s.uid = u.uid", kept_to(SALES), False),
        ("WITH t AS (SELECT amount FROM dw.sales) SELECT amount FROM t", kept_to(SALES), True),
        # A column denied since: named, or read by a star.
        (f"SELECT sum(amount) FROM {SALES}", kept_to(SALES, denied=(f"{SALES}.amount",)), False),
        (f"SELECT * FROM {SALES}", kept_to(SALES, denied=(f"{SALES}.amount",)), False),
        (f"SELECT s.* FROM {SALES} s", kept_to(SALES, denied=(f"{SALES}.amount",)), False),
        # A count of rows reads no column.
        (f"SELECT count(*) FROM {SALES}", kept_to(SALES, denied=(f"{SALES}.amount",)), True),
        (f"SELECT sum(qty) FROM {SALES}", kept_to(SALES, denied=(f"{SALES}.amount",)), True),
        (f"SELECT * FROM {SALES}", kept_to(SALES, no_star=(SALES,)), False),
        # What cannot be read is not shown to a member kept to part of the data.
        ("SELECT amount FROM sales", kept_to(SALES), False),
        ("SELEC amount FROM", kept_to(SALES), False),
    ],
)
def test_an_answer_is_shown_while_its_reader_may_read_what_it_read(sql, scope, shown):
    served = within_scope(answered(sql), scope)
    if shown:
        assert served.withheld == "" and served.answer is not None
    else:
        assert served.withheld == NARROWED
        assert served.answer is None and served.question == "매출"


def test_a_comparison_that_read_beyond_the_scope_withholds_the_question():
    question = answered(f"SELECT sum(amount) FROM {SALES}").model_copy(
        update={"ontop": OntopRun(status="answered", sql="SELECT x FROM dw.users", rows=[["7"]])}
    )
    served = within_scope(question, kept_to(SALES))
    assert served.withheld == NARROWED and served.ontop is None


def test_what_the_documents_say_is_shown_only_to_a_reader_of_all_the_data():
    said = DocumentEvidence(
        document_id="d", document="memo", kind="fact", text="t", quote="q", segment=0
    )
    question = answered(f"SELECT sum(amount) FROM {SALES}", evidence=[said])
    assert within_scope(question, EVERYTHING).answer.evidence == [said]
    served = within_scope(question, kept_to(SALES))
    assert served.withheld == "" and served.answer.evidence == []
    assert served.answer.rows == [["4242"]]


def test_a_question_served_withheld_is_never_written():
    served = within_scope(answered("SELECT x FROM dw.secret"), kept_to())
    with pytest.raises(ValueError):
        stored_json(served)
    with pytest.raises(ValueError):
        InMemoryQuestionRepository().put(served)


def test_a_turn_withheld_says_nothing_to_the_question_after_it():
    earlier = answered(f"SELECT sum(amount) FROM {SALES}")
    later = earlier.model_copy(
        update={"id": "question-2", "asked_at": ASKED.replace(day=2), "answer": None}
    )
    assert history_of([earlier, later], later)  # read in its light
    turns = [within_scope(q, kept_to()) for q in (earlier, later)]
    assert history_of(turns, later) == []
