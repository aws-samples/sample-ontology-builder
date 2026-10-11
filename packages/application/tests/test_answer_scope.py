"""What a stored answer read, held to its reader's scope as it is now (answer_scope): by
the tables its SQL and its comparison's SQL read and the columns they name, compared as
the firewall compares them; an answer that cannot be read is withheld from a member kept
to part of the data, and a withheld question is never written."""

from datetime import UTC, datetime

import pytest

from application.questions.answer_scope import NARROWED, within_scope
from application.questions.conversation_state import history_of
from application.questions.question_store import (
    AnsweredScope,
    InMemoryQuestionRepository,
    OntopRun,
    Question,
    stored_json,
)
from core.documents.evidence import DocumentEvidence
from core.query.answer import Answer, Fallthrough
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


def test_the_sql_of_a_path_passed_on_is_shown_only_while_it_reads_within_the_scope():
    """The final SQL is within the scope; an earlier path's SQL (fallthrough) read a table
    the reader no longer may: that SQL alone is taken out, the answer shown."""
    question = answered(
        f"SELECT n FROM {SALES}",
        fallthrough=[
            Fallthrough(
                engine="queryspec", kind="refused", reason="r", sql="SELECT x FROM dw.secret"
            )
        ],
    )
    question = question.model_copy(update={"answered_within": AnsweredScope.of(kept_to(SALES))})
    served = within_scope(question, kept_to(SALES))
    assert served.withheld == "" and served.answer.fallthrough[0].sql == ""
    assert "dw.secret" not in served.model_dump_json()
    wider = within_scope(question, kept_to(SALES, "dw.secret"))
    assert wider.answer.fallthrough[0].sql == "SELECT x FROM dw.secret"


def said_without_sql(within: DataScope | None) -> Question:
    return Question(
        id="question-2",
        project_id="p",
        question="매출",
        asked_by="vera",
        asked_at=ASKED,
        status="not_answerable",
        answer=Answer(
            question="매출",
            status="not_answerable",
            message="dw.secret.price 컬럼으로는 셀 수 없습니다",
            knowledge_version=1,
        ),
        answered_within=None if within is None else AnsweredScope.of(within),
    )


def test_what_an_answer_says_without_sql_is_held_to_the_scope_it_was_made_within():
    made_with_secret = said_without_sql(kept_to(SALES, "dw.secret"))
    assert within_scope(made_with_secret, kept_to(SALES)).withheld == NARROWED
    assert within_scope(made_with_secret, kept_to(SALES, "dw.secret")).withheld == ""
    # Made within the reader's scope as it is now: shown.
    made_now = said_without_sql(kept_to(SALES))
    assert within_scope(made_now, kept_to(SALES)).withheld == ""
    # A column denied since, in a table it could read then.
    denied_since = kept_to(SALES, "dw.secret", denied=("dw.secret.price",))
    assert within_scope(made_with_secret, denied_since).withheld == NARROWED


def test_what_an_answer_said_without_sql_before_its_scope_was_kept_is_withheld():
    assert within_scope(said_without_sql(None), kept_to(SALES)).withheld == NARROWED
    assert within_scope(said_without_sql(None), EVERYTHING).withheld == ""


def test_the_scope_an_answer_was_made_within_is_stored_but_never_served():
    question = said_without_sql(kept_to(SALES, "dw.secret"))
    assert "answered_within" not in question.model_dump_json()
    assert "dw.secret" in stored_json(question).split('"answered_within"')[1]
    kept = InMemoryQuestionRepository()
    kept.put(question)
    assert kept.get("p", "question-2").answered_within == question.answered_within


def test_the_paths_passed_on_are_kept_only_where_the_scope_made_within_is_covered():
    shown = answered(
        f"SELECT n FROM {SALES}",
        fallthrough=[
            Fallthrough(engine="queryspec", kind="refused", reason="dw.secret 이 없어 넘김")
        ],
    )
    assert within_scope(shown, kept_to(SALES)).answer.fallthrough == []
    made = shown.model_copy(update={"answered_within": AnsweredScope.of(kept_to(SALES))})
    assert within_scope(made, kept_to(SALES)).answer.fallthrough == made.answer.fallthrough


def test_a_failed_runs_error_is_held_to_the_scope_it_was_made_within():
    """A run that failed records its error alone (no answer): the error may name a
    column its asker could read then, and is shown only while that scope is covered."""
    failed = Question(
        id="question-3",
        project_id="p",
        question="매출",
        asked_by="vera",
        asked_at=ASKED,
        status="failed",
        error="dw.secret.price 를 읽지 못했습니다",
        answered_within=AnsweredScope.of(kept_to(SALES, "dw.secret")),
    )
    assert within_scope(failed, kept_to(SALES)).withheld == NARROWED
    assert within_scope(failed, kept_to(SALES)).error == ""
    assert within_scope(failed, kept_to(SALES, "dw.secret")).error == failed.error
    unkept = failed.model_copy(update={"answered_within": None})
    assert within_scope(unkept, kept_to(SALES, "dw.secret")).withheld == NARROWED


def test_what_an_answer_says_beside_its_rows_is_dropped_where_its_scope_is_not_covered():
    """Its SQL reads within the scope: its rows are shown. Its reading of the question
    was made within a wider scope: said without it."""
    from core.query.spec import QuerySpec

    question = answered(
        f"SELECT n FROM {SALES}",
        reason_shown="dw.secret.price 대신 매출로 셌습니다",
        message="dw.secret 은 쓰지 않았습니다",
        spec=QuerySpec(answerable=True, reason="dw.secret.price 를 피함"),
    ).model_copy(update={"answered_within": AnsweredScope.of(kept_to(SALES, "dw.secret"))})
    served = within_scope(question, kept_to(SALES))
    assert served.withheld == "" and served.answer.rows == [["4242"]]
    assert "dw.secret" not in served.model_dump_json()
    whole = within_scope(question, kept_to(SALES, "dw.secret"))
    assert whole.answer.reason_shown == question.answer.reason_shown


def test_a_reply_that_reads_no_data_is_within_every_scope():
    greeting = said_without_sql(None).model_copy(
        update={"status": "chat", "answered_within": AnsweredScope(tables=[])}
    )
    assert within_scope(greeting, kept_to()).withheld == ""
    assert within_scope(greeting, kept_to(SALES, denied=(f"{SALES}.n",))).withheld == ""


def test_a_later_paths_answer_is_served_without_the_queryspecs_reading_where_not_covered():
    """The QuerySpec read the question as a metric of a table no longer allowed, failed,
    and a later path answered from an allowed one: its SQL reads within the scope, the
    spec it carries does not, and is not served (its estimate neither). An answer the
    QuerySpec compiled keeps its spec: what it names, its SQL read."""
    from core.query.spec import Measure, QuerySpec

    secret = QuerySpec(
        answerable=True, measures=[Measure(metric="dw.secret.price_sum", label="가격")]
    )
    later = answered(f"SELECT n FROM {SALES}", engine="ontop", spec=secret).model_copy(
        update={"answered_within": AnsweredScope.of(kept_to(SALES, "dw.secret"))}
    )
    served = within_scope(later, kept_to(SALES))
    assert served.answer.rows == [["4242"]] and served.answer.spec is None
    assert "dw.secret" not in served.model_dump_json()
    assert within_scope(later, kept_to(SALES, "dw.secret")).answer.spec == secret

    own = QuerySpec(answerable=True, measures=[Measure(metric=f"{SALES}.n_sum", label="합계")])
    compiled = later.model_copy(
        update={"answer": later.answer.model_copy(update={"engine": "queryspec", "spec": own})}
    )
    assert within_scope(compiled, kept_to(SALES)).answer.spec == own


def test_every_field_of_an_answer_and_its_spec_is_decided_served_or_not():
    """A field added to Answer or QuerySpec is not served to a narrowed reader by default
    nor dropped by default: it is placed in one set or the other (answer_scope)."""
    from application.questions import answer_scope
    from core.query.spec import QuerySpec

    for model, computed, said in (
        (Answer, answer_scope.COMPUTED_ANSWER, answer_scope.SAID_ANSWER),
        (QuerySpec, answer_scope.COMPUTED_SPEC, answer_scope.SAID_SPEC),
    ):
        assert not computed & said
        assert computed | said == set(model.model_fields), model.__name__


def test_the_queryspecs_own_answer_is_served_without_what_it_assumed_where_not_covered():
    """The QuerySpec compiled the SQL that read an allowed table, and said it read a word
    as a column of one no longer allowed: its computed fields are served, what it assumed
    (and the words it used) is not (2026-10-11 review: assumed_terms' meaning and refers
    named the private table and column)."""
    from core.query.spec import AssumedTerm, Measure, QuerySpec, TermRef

    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=f"{SALES}.n_sum", label="합계")],
        used_terms=["비밀회원"],
        assumed_terms=[
            AssumedTerm(
                term="회원",
                meaning="dw.secret.member_id 의 회원으로 읽었습니다.",
                refers=[TermRef(table="dw.secret", column="member_id")],
            )
        ],
    )
    question = answered(f"SELECT n FROM {SALES}", spec=spec).model_copy(
        update={"answered_within": AnsweredScope.of(kept_to(SALES, "dw.secret"))}
    )
    served = within_scope(question, kept_to(SALES))
    assert served.answer.spec is not None
    assert served.answer.spec.measures == spec.measures
    assert served.answer.spec.assumed_terms == [] and served.answer.spec.used_terms == []
    assert (
        "dw.secret" not in served.model_dump_json() and "비밀회원" not in served.model_dump_json()
    )
    whole = within_scope(question, kept_to(SALES, "dw.secret"))
    assert whole.answer.spec == spec
