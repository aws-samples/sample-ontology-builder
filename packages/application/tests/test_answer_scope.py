"""What a stored answer read, held to its reader's scope as it is now (answer_scope): by
the tables its SQL and its comparison's SQL read and the columns they name, compared as
the firewall compares them; an answer that cannot be read is withheld from a member kept
to part of the data, and a withheld question is never written."""

import json
from datetime import UTC, datetime

import pytest

from application.questions import answer_scope
from application.questions.answer_scope import NARROWED, QuestionReads, Relations, relations
from application.questions.conversation_state import history_of
from application.questions.question_store import (
    AnsweredScope,
    InMemoryQuestionRepository,
    OntopRun,
    Question,
    stored_json,
)
from core.documents.evidence import DocumentEvidence
from core.knowledge.model import STORED, ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.answer import Answer, Fallthrough
from core.query.firewall import EVERYTHING, DataScope

ASKED = datetime(2026, 10, 1, tzinfo=UTC)
SALES = "dw.sales"


def knowledge(*tables: TableKnowledge, scoped: bool = False) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=ASKED,
        analysis_runs=[],
        tables=list(tables),
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
        **(
            {"identifier_format": "scoped-v1", "schema_version": 3, "identifier_manifest": "m"}
            if scoped
            else {}
        ),
    )


def undocumented(names: Relations) -> QuestionReads:
    """`names` in a project whose knowledge no document said any of."""
    return QuestionReads(names, dict, lambda version, scope: False)


# Legacy knowledge names a table by its physical name: the cases below, written before
# scoped identifiers, read it so.
LEGACY = undocumented(relations(knowledge()))


def within_scope(question: Question, scope: DataScope) -> Question:
    return answer_scope.within_scope(question, scope, LEGACY)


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
            **{"document_definitions": {}, **fields},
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


def test_requirement_judgments_are_not_carried_into_a_narrower_read_scope():
    coverage = {
        "state": "partial",
        "requirements": [{"requested": "Explain dw.secret", "reason": "private policy"}],
    }
    question = answered(f"SELECT sum(amount) FROM {SALES}", coverage=coverage)
    assert within_scope(question, EVERYTHING).answer.coverage == coverage
    served = within_scope(question, kept_to(SALES))
    assert served.answer.rows == [["4242"]]
    assert served.answer.coverage == {}
    assert "private policy" not in served.model_dump_json()


def test_scope_selection_is_removed_when_the_original_data_scope_is_no_longer_covered():
    from core.query.scope_selection import scope_selection

    selection = scope_selection("Compare service records", 1, ["Public records", "Private records"])
    question = answered(f"SELECT sum(amount) FROM {SALES}", scope_selection=selection)
    assert within_scope(question, EVERYTHING).answer.scope_selection == selection
    served = within_scope(question, kept_to(SALES))
    assert served.answer.rows == [["4242"]]
    assert served.answer.scope_selection is None
    assert "Private records" not in served.model_dump_json()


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
        update={"status": "chat", "answered_within": AnsweredScope.of(kept_to())}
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


def test_what_its_writer_looked_at_is_served_only_within_the_scope_it_looked_in():
    """The answer's SQL reads an allowed table; a look before it read another."""
    from core.query.explored import Explored, Learned, Looked

    looked = Looked(
        number=1,
        why="how many share a price",
        sql="SELECT MAX(price) AS p FROM dw.secret",
        status="read",
        tables=["dw.secret"],
        rows=1,
    )
    fact = Learned(look=1, fact="the highest price is 777", kind="observed")
    explored = Explored(knowledge_version=1, looks=[looked], learned=[fact])
    question = answered(f"SELECT n FROM {SALES}", engine="direct", explored=explored).model_copy(
        update={"answered_within": AnsweredScope.of(kept_to(SALES, "dw.secret"))}
    )
    served = within_scope(question, kept_to(SALES))
    assert served.answer.rows == [["4242"]] and served.answer.explored is None
    assert "dw.secret" not in served.model_dump_json() and "777" not in served.model_dump_json()
    assert within_scope(question, kept_to(SALES, "dw.secret")).answer.explored == explored


def test_every_field_of_an_answer_and_its_spec_is_decided_served_or_not():
    """A field added to Answer or QuerySpec is not served to a narrowed reader by default
    nor dropped by default: it is placed in one set or the other (answer_scope)."""
    from application.questions import answer_scope
    from core.query.spec import QuerySpec

    for model, computed, said in (
        (Answer, answer_scope.COMPUTED_ANSWER, answer_scope.SAID_ANSWER),
        (QuerySpec, answer_scope.COMPUTED_SPEC, answer_scope.SAID_SPEC),
        (Question, answer_scope.COMPUTED_QUESTION, answer_scope.SAID_QUESTION),
        (OntopRun, answer_scope.COMPUTED_ONTOP, answer_scope.SAID_ONTOP),
    ):
        assert not computed & said
        assert computed | said == set(model.model_fields), model.__name__


def test_every_note_code_is_decided_served_or_not():
    """A note code added to the catalogue is placed too: a narrowed reader is served a
    note only by a code decided computed (answer_scope.COMPUTED_NOTES)."""
    from application.questions import answer_scope
    from core.query.notes import KO, Note

    assert not answer_scope.COMPUTED_NOTES & answer_scope.SAID_NOTES
    assert set(KO) == answer_scope.COMPUTED_NOTES | answer_scope.SAID_NOTES
    # Its words are its code's and values': no field of its own to clear.
    assert set(Note.model_fields) == {"code", "params"}


def test_relationship_labels_are_removed_when_the_original_scope_is_no_longer_covered():
    from core.query.notes import note

    selected = note("join.selected", reference="old private label", relationship="old role")
    question = answered(f"SELECT n FROM {SALES}", notes=[selected]).model_copy(
        update={"answered_within": AnsweredScope.of(kept_to(SALES, "dw.secret"))}
    )
    assert within_scope(question, kept_to(SALES, "dw.secret")).answer.notes == [selected]
    narrowed = within_scope(question, kept_to(SALES))
    assert narrowed.answer.rows == [["4242"]]
    assert not narrowed.answer.notes
    assert "old private label" not in narrowed.model_dump_json()


def test_selection_limit_notice_is_kept_with_the_allowed_sql_without_private_references():
    from core.query.notes import note

    notice = note("answer.selection_uncounted")
    question = answered(f"SELECT n FROM {SALES}", notes=[notice]).model_copy(
        update={"answered_within": AnsweredScope.of(kept_to(SALES, "dw.secret"))}
    )
    narrowed = within_scope(question, kept_to(SALES))
    assert narrowed.answer.rows == [["4242"]]
    assert narrowed.answer.notes == [notice]
    assert notice.params == {}


def test_the_queryspecs_own_answer_is_served_without_what_it_assumed_where_not_covered():
    """The QuerySpec compiled the SQL that read an allowed table, and said it read a word
    as a column of one no longer allowed: its computed fields are served, what it assumed
    (and the words it used) is not (assumed_terms' meaning and refers name the private
    table and column)."""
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


# Two tables a member could read when they asked: the answer's SQL reads the public one;
# the private one is named by what was said beside it.
PUBLIC, PRIVATE = "dw.public", "dw.private"
PRIVATE_TABLE, PRIVATE_COLUMN = "비공개VIP회원표", "비공개VIP식별자"
PRIVATE_METRIC = "비공개VIP회원수"


def two_tables(**fields):
    from core.knowledge.model import (
        ColumnKnowledge,
        KnowledgeSnapshot,
        MetricKnowledge,
        TableKnowledge,
    )

    def metric(table: str, label: str) -> MetricKnowledge:
        return MetricKnowledge(
            id=f"{table}.n",
            name="n",
            label=label,
            table=table,
            aggregation="count",
            target_column=None,
            time_column=None,
            status="valid",
        )

    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=ASKED,
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id=PUBLIC,
                source_id="s",
                database="dw",
                name="public",
                label="공개 회원",
                role="event",
                columns=[ColumnKnowledge(name="id", type="bigint", role="identifier")],
            ),
            TableKnowledge(
                id=PRIVATE,
                source_id="s",
                database="dw",
                name="private",
                label=PRIVATE_TABLE,
                role="dimension",
                columns=[
                    ColumnKnowledge(
                        name="private_id", type="bigint", role="identifier", label=PRIVATE_COLUMN
                    )
                ],
            ),
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[metric(PUBLIC, "회원 수"), metric(PRIVATE, PRIVATE_METRIC)],
        **fields,
    )


def computed(spec: dict, snapshot=None) -> Question:
    """`spec` answered by the QuerySpec over the two tables, its SQL reading the public
    one alone; stored made within both."""
    from core.analysis.athena import QueryResult
    from core.query.answer import answer

    class Model:
        def converse(self, **_request):
            content = [{"toolUse": {"input": spec}}]
            return {"output": {"message": {"content": content}}, "usage": {}}

    read: list[str] = []

    def run(table, sql, *_args, **_kwargs):
        read.append(table)
        return QueryResult(columns=["m0"], rows=[["1"]], scanned_bytes=0)

    found = answer(
        "회원 건수",
        snapshot or two_tables(),
        client=Model(),
        model_id="fake",
        run_sql=run,
        today=ASKED.date(),
    )
    assert found.status == "answered" and found.engine == "queryspec" and read == [PUBLIC]
    return Question(
        id="question-4",
        project_id="p",
        question="회원 건수",
        asked_by="vera",
        asked_at=ASKED,
        status="answered",
        answer=found,
        answered_within=AnsweredScope.of(kept_to(PUBLIC, PRIVATE)),
    )


COUNTED = {"answerable": True, "measures": [{"metric": f"{PUBLIC}.n", "label": "건수"}]}


def test_the_models_reason_kept_as_a_note_is_not_served_where_its_scope_is_not_covered():
    """The path keeps the model's reason among the notes too (a text note, its ids said
    by their labels): cleared from reason_shown and spec.reason, it was served there
    (the private column's label)."""
    reason = f"{PRIVATE}.private_id 대신 공개 회원의 행을 셌습니다."
    question = computed(COUNTED | {"reason": reason})
    assert any(n.code == "text" and PRIVATE_COLUMN in n.text for n in question.answer.notes)
    served = within_scope(question, kept_to(PUBLIC))
    assert served.withheld == "" and served.answer.rows == [["1"]]
    assert all(n.code != "text" for n in served.answer.notes)
    assert PRIVATE_COLUMN not in served.model_dump_json()
    whole = within_scope(question, kept_to(PUBLIC, PRIVATE))
    assert whole.answer.notes == question.answer.notes


def test_a_note_naming_another_definition_is_not_served_where_its_scope_is_not_covered():
    """Two definitions of one figure: the answer counted the public one, its note names
    the private one, metric and table, neither of which its SQL read; the notes of what
    it computed stay."""
    from core.knowledge.model import DefinitionPair

    pair = DefinitionPair(metrics=(f"{PUBLIC}.n", f"{PRIVATE}.n"), agree=False)
    question = computed(COUNTED, two_tables(definition_pairs=[pair]))
    codes = [n.code for n in question.answer.notes]
    assert "figure.other_definition" in codes
    served = within_scope(question, kept_to(PUBLIC))
    assert served.withheld == "" and served.answer.rows == [["1"]]
    assert [n.code for n in served.answer.notes] == [
        c for c in codes if c != "figure.other_definition"
    ]
    body = served.model_dump_json()
    assert PRIVATE_TABLE not in body and PRIVATE_METRIC not in body
    assert within_scope(question, kept_to(PUBLIC, PRIVATE)).answer.notes == question.answer.notes


def test_a_note_is_served_by_its_code_and_each_phrase_said_inside_it():
    from core.query.notes import note

    gap = note("measure.gap", measure="건수", per="회원", unit=note("unit.day"))
    worded = note("measure.gap", measure="건수", per="회원", unit=note("text", text="dw.secret"))
    question = answered(f"SELECT n FROM {SALES}", notes=[gap, worded]).model_copy(
        update={"answered_within": AnsweredScope.of(kept_to(SALES, "dw.secret"))}
    )
    assert within_scope(question, kept_to(SALES)).answer.notes == [gap]


def compared_within(within: DataScope | None) -> Question:
    """An answer made within the sales table; a comparison of it, asked within `within`
    (None: before that was kept), said why naming a secret column."""
    said = OntopRun(
        status="not_answerable",
        sparql="PREFIX s: <urn:dw.secret.price>",
        message="dw.secret.price 의 뜻을 확인해야 합니다",
        compared_within=None if within is None else AnsweredScope.of(within),
    )
    return answered(f"SELECT n FROM {SALES}").model_copy(
        update={"ontop": said, "answered_within": AnsweredScope.of(kept_to(SALES))}
    )


def test_what_a_comparison_said_is_held_to_the_scope_it_was_asked_within():
    question = compared_within(kept_to(SALES, "dw.secret"))
    served = within_scope(question, kept_to(SALES))
    assert served.answer == question.answer  # made within the reader's scope
    assert served.ontop.status == "not_answerable"
    assert served.ontop.message == served.ontop.sparql == ""
    assert "dw.secret" not in served.model_dump_json()
    assert within_scope(question, kept_to(SALES, "dw.secret")).ontop == question.ontop
    # Asked within the reader's scope as it is now: said as it was.
    now = compared_within(kept_to(SALES))
    assert within_scope(now, kept_to(SALES)).ontop == now.ontop


def test_a_comparison_stored_before_its_scope_was_kept_says_nothing_to_a_narrowed_reader():
    question = compared_within(None)
    served = within_scope(question, kept_to(SALES))
    assert served.ontop.message == served.ontop.sparql == ""
    assert within_scope(question, EVERYTHING).ontop == question.ontop


def test_the_scope_a_comparison_was_asked_within_is_stored_but_never_served():
    question = compared_within(kept_to(SALES, "dw.secret"))
    assert "compared_within" not in question.model_dump_json()
    stored = json.loads(stored_json(question))
    assert stored["ontop"]["compared_within"]["tables"] == ["dw.sales", "dw.secret"]
    read = Question.model_validate_json(stored_json(question), context=STORED)
    assert read.ontop.compared_within == question.ontop.compared_within


def test_a_question_served_with_some_of_it_left_out_is_never_written():
    """Not withheld, but served without what it said beside its rows (made within a wider
    scope) or without its evidence: not the question either, and written it would lose
    what was left out. The question served as it is may be."""
    question = answered(
        f"SELECT n FROM {SALES}", reason_shown="dw.secret 대신 셌습니다"
    ).model_copy(update={"answered_within": AnsweredScope.of(kept_to(SALES, "dw.secret"))})
    served = within_scope(question, kept_to(SALES))
    assert served.withheld == "" and served.answer.reason_shown == ""
    for copy in (served, served.model_copy(update={"status": "answered"})):
        with pytest.raises(ValueError):
            stored_json(copy)
        with pytest.raises(ValueError):
            InMemoryQuestionRepository().put(copy)
    whole = within_scope(question, kept_to(SALES, "dw.secret"))
    assert whole is question and stored_json(whole)


# Scoped knowledge: a table is named by its registry id, found from the physical name an
# answer's SQL reads only where one table has that name.
SALES_ID, SECRET_ID = "table_" + "a" * 32, "table_" + "b" * 32
TWINS = ("table_" + "c" * 32, "table_" + "d" * 32)


def table(id: str, name: str, source: str = "s", *columns: str) -> TableKnowledge:
    return TableKnowledge(
        id=id,
        source_id=source,
        database="dw",
        name=name,
        columns=[ColumnKnowledge(name=c, type="string") for c in columns or ("amount",)],
    )


SCOPED = undocumented(
    relations(
        knowledge(
            table(SALES_ID, "sales", "s", "amount", "qty", "payload.id"),
            table(SECRET_ID, "secret"),
            # Two sources hold a table of one name: the SQL names neither once.
            table(TWINS[0], "twin", "s"),
            table(TWINS[1], "twin", "t"),
            scoped=True,
        )
    )
)


@pytest.mark.parametrize(
    ("sql", "scope", "shown"),
    [
        (f"SELECT sum(amount) FROM {SALES}", kept_to(SALES_ID), True),
        ('SELECT sum(amount) FROM "DW"."Sales"', kept_to(SALES_ID), True),
        ("SELECT sum(amount) FROM dw.secret", kept_to(SALES_ID), False),
        (
            f"SELECT s.amount FROM {SALES} s JOIN dw.secret u ON s.amount = u.amount",
            kept_to(SALES_ID),
            False,
        ),
        (f"SELECT sum(amount) FROM {SALES}", kept_to(SALES_ID, SECRET_ID), True),
        # A column denied: named, or read by a star; a count of rows reads none.
        (
            f"SELECT sum(amount) FROM {SALES}",
            kept_to(SALES_ID, denied=(f"{SALES_ID}.amount",)),
            False,
        ),
        (f"SELECT * FROM {SALES}", kept_to(SALES_ID, denied=(f"{SALES_ID}.amount",)), False),
        (f"SELECT count(*) FROM {SALES}", kept_to(SALES_ID, denied=(f"{SALES_ID}.amount",)), True),
        (f"SELECT * FROM {SALES}", kept_to(SALES_ID, no_star=(SALES_ID,)), False),
        # A column whose name holds a dot (a field path) is of the scoped table before it.
        (
            f'SELECT "payload.id" FROM {SALES}',
            kept_to(SALES_ID, denied=(f"{SALES_ID}.payload.id",)),
            False,
        ),
        (
            f"SELECT sum(qty) FROM {SALES}",
            kept_to(SALES_ID, denied=(f"{SALES_ID}.payload.id",)),
            True,
        ),
        # Fail closed: a relation the knowledge does not name, or names twice, is read as
        # outside every scope, even one listing it by name or listing both tables.
        ("SELECT amount FROM dw.unknown", kept_to(SALES_ID, "dw.unknown"), False),
        ("SELECT amount FROM dw.twin", kept_to(*TWINS), False),
        # Its physical name is no scoped table's id.
        (f"SELECT sum(amount) FROM {SALES}", kept_to(SALES), False),
    ],
)
def test_scoped_knowledge_reads_an_answers_tables_by_their_ids(sql, scope, shown):
    served = answer_scope.within_scope(answered(sql), scope, SCOPED)
    assert (served.withheld == "") is shown
    assert (served.answer is not None) is shown


def test_no_knowledge_names_no_table_and_withholds_every_sql_answer():
    nothing = relations(None)
    served = answer_scope.within_scope(
        answered(f"SELECT sum(amount) FROM {SALES}"), kept_to(SALES), nothing
    )
    assert served.withheld == NARROWED


def test_a_question_with_no_sql_reads_no_knowledge():
    def never():
        raise AssertionError("no relation to name")

    greeting = answered("").model_copy(
        update={"answered_within": AnsweredScope.of(kept_to(SALES_ID))}
    )
    assert (
        answer_scope.within_scope(greeting, kept_to(SALES_ID), answer_scope.lazily(never)).withheld
        == ""
    )


def test_a_scoped_column_denied_since_is_of_its_table_however_many_dots_it_holds():
    """_covers: a column denied now, of a table the earlier scope could read, narrows it."""
    made = answered("").model_copy(
        update={
            "answer": None,
            "error": "실패",
            "answered_within": AnsweredScope.of(kept_to(SALES_ID)),
        }
    )
    denied = kept_to(SALES_ID, denied=(f"{SALES_ID}.payload.id",))
    assert answer_scope.within_scope(made, denied, SCOPED).withheld == NARROWED
    assert answer_scope.within_scope(made, kept_to(SALES_ID), SCOPED).withheld == ""


def test_response_language_is_kept_without_exposing_a_withheld_answer():
    question = answered(f"SELECT n FROM {SALES}").model_copy(update={"response_language": "ja"})
    served = within_scope(question, kept_to("dw.other"))
    assert served.answer is None and served.withheld
    assert served.response_language == "ja"


def test_parallel_relation_lookups_load_one_catalog_without_sharing_authorization():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Event, Lock

    from application.questions.answer_scope import lazily

    start = Barrier(8)
    entered = Event()
    release = Event()
    calls = []
    calls_lock = Lock()

    def load():
        with calls_lock:
            calls.append(True)
        entered.set()
        assert release.wait(2)
        return None

    resolve = lazily(load)

    def read():
        start.wait()
        return resolve("dw.records")

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(read) for _ in range(8)]
        assert entered.wait(2)
        release.set()
        assert [future.result(timeout=2) for future in futures] == [None] * 8
    assert calls == [True]


GUIDE = "document:guide"
WITHIN = {
    "every document": AnsweredScope.of(EVERYTHING),
    "the guide": AnsweredScope(tables=[SALES], documents=[GUIDE]),
    "no document": AnsweredScope(tables=[SALES], documents=[]),
    # Kept before the documents were part of a scope.
    "not kept": AnsweredScope(tables=[SALES]),
}
SPOKEN = QuestionReads(LEGACY.names, dict, lambda version, scope: True)


@pytest.mark.parametrize(
    ("within", "recorded", "reads", "shown"),
    [
        # Asked with the documents they read now, or fewer: theirs, whatever documents say.
        ("the guide", {}, SPOKEN, {GUIDE}),
        ("no document", {}, SPOKEN, {GUIDE, ""}),
        # With more: only where nothing they read of the knowledge is a document's.
        ("every document", {}, SPOKEN, set()),
        ("not kept", {}, SPOKEN, set()),
        ("every document", {}, LEGACY, {GUIDE, ""}),
        ("not kept", {}, LEGACY, {GUIDE, ""}),
        ("the guide", {}, LEGACY, {GUIDE, ""}),
        # What it was read with is not known: it may be a definition withdrawn since.
        ("every document", None, LEGACY, set()),
        ("every document", {"unverifiable": "too deep"}, LEGACY, set()),
        ("the guide", None, SPOKEN, {GUIDE}),
        # A definition of a document it was read with is said by its SQL, whoever asked.
        ("no document", {"payroll#word-1": "d"}, LEGACY, set()),
        ("every document", {"guide#word-1": "d"}, LEGACY, {GUIDE}),
        # So is what it was computed by of a document that defines no word of it, or of one
        # nobody can name.
        ("every document", {"guide#word-1": "d", "guide#taken": "d"}, LEGACY, {GUIDE}),
        ("every document", {"guide#word-1": "d", "payroll#taken": "d"}, LEGACY, set()),
        ("every document", {"guide#word-1": "d", "#taken": "d"}, LEGACY, set()),
        # Nothing tells what the knowledge says: it is not shown.
        ("every document", {}, LEGACY.names, set()),
        ("no document", {}, LEGACY.names, {GUIDE, ""}),
    ],
)
def test_an_answer_is_shown_while_its_reader_may_read_the_documents_it_was_read_with(
    within, recorded, reads, shown
):
    question = answered(
        f"SELECT sum(amount) AS n FROM {SALES}", document_definitions=recorded
    ).model_copy(update={"answered_within": WITHIN[within]})
    for granted in ("", GUIDE):
        scope = DataScope(
            tables=frozenset({SALES}), documents=frozenset({granted} if granted else ())
        )
        served = answer_scope.within_scope(question, scope, reads)
        if granted in shown:
            assert served.withheld == "" and served.answer.sql, granted
            # A copy served once and held to its reader again (get_question) is served alike.
            again = answer_scope.within_scope(served, scope, reads)
            assert again.withheld == "" and again.answer.sql == served.answer.sql
        else:
            assert served.withheld == answer_scope.SOURCE and served.answer is None, granted
    # A reader of all of the data reads every document.
    assert answer_scope.within_scope(question, EVERYTHING, reads) is question


def test_what_a_document_works_out_is_told_to_nobody_who_may_not_read_it_since():
    """An answer says what the case in a document comes to by either way of counting. Of the
    document taken from its reader, nothing is left of the answer; of a table, its rows are."""
    from core.query.notes import note

    told = note("figure.document_example_apart", word="Fee", by_rule="12.50", written="10.00")
    question = answered(
        f"SELECT sum(amount) AS n FROM {SALES}", document_definitions={"guide#w": "d"}, notes=[told]
    ).model_copy(
        update={"answered_within": AnsweredScope(tables=["dw.x", SALES], documents=[GUIDE])}
    )

    def served(*tables: str, documents: tuple[str, ...] = (GUIDE,)) -> Question:
        scope = DataScope(tables=frozenset(tables), documents=frozenset(documents))
        return answer_scope.within_scope(question, scope, LEGACY)

    assert served(SALES, "dw.x").answer.notes == [told]
    fewer = served(SALES)
    assert fewer.answer.rows == [["4242"]] and fewer.answer.notes == []
    gone = served(SALES, "dw.x", documents=())
    assert gone.withheld == answer_scope.SOURCE and gone.answer is None
    assert all(n not in x.model_dump_json() for x in (fewer, gone) for n in ("12.50", "10.00"))


def test_a_comparison_made_with_more_documents_than_its_reader_reads_withholds_the_question():
    sql = f"SELECT sum(amount) AS n FROM {SALES}"
    question = answered(sql).model_copy(
        update={
            "answered_within": WITHIN["no document"],
            "ontop": OntopRun(
                status="answered",
                started_at=ASKED,
                sql=sql,
                compared_within=WITHIN["every document"],
            ),
        }
    )
    scope = DataScope(tables=frozenset({SALES}))
    assert answer_scope.within_scope(question, scope, SPOKEN).withheld == answer_scope.SOURCE
    assert answer_scope.within_scope(question, scope, LEGACY).ontop.sql == sql


def test_a_scope_kept_says_the_documents_granted_and_never_what_a_collection_held():
    scope = DataScope(
        tables=frozenset({SALES}),
        documents=frozenset({GUIDE, "collection:manuals"}),
        collected={"safety": "collection:manuals"},
    )
    kept = AnsweredScope.of(scope)
    assert kept.documents == ["collection:manuals", GUIDE]
    assert "safety" not in kept.model_dump_json()
    read = AnsweredScope.model_validate_json(kept.model_dump_json()).as_scope()
    # The same grant; its documents are found again before any of them is read.
    assert read == scope and not read.reads_document("safety")
    # Of all of the data, and of a record from before: nothing is written of the documents.
    for whole in (AnsweredScope.of(EVERYTHING), WITHIN["not kept"]):
        assert whole.documents is None and "documents" not in whole.model_dump_json()
    assert AnsweredScope.of(EVERYTHING).as_scope() == EVERYTHING


def test_no_visible_relationship_is_withheld_and_inferred_join_ids_require_current_evidence():
    from core.query.read import Read, ReadJoin
    from core.query.row_scope import RowScope

    scope = DataScope(rows=(RowScope(table=SALES, column="area", values=frozenset({"north"})),))
    q = said_without_sql(scope)
    q.answer.fallthrough = [
        Fallthrough(engine="queryspec", kind="not_answerable", reason="", code="access.condition")
    ]
    hidden = within_scope(q, scope)
    assert hidden.withheld == "access.condition" and hidden.answer is None
    # A prior answer can name an inaccessible route by ID alongside the correct columns.
    q.answer.fallthrough = []
    q.answer.read = Read(
        knowledge_version=1,
        tables=[],
        joins=[ReadJoin(child="dw.items.key", parent="dw.sales.key", join="private-region")],
    )
    safe = within_scope(q, scope)
    assert safe.answer.read.joins == [ReadJoin(child="dw.items.key", parent="dw.sales.key")]
    assert within_scope(q, EVERYTHING).answer.read.joins[0].join == "private-region"
