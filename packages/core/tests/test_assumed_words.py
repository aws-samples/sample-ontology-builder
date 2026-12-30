"""A word the spec's writer tied to the data by its own guess is asked back before any
answer rests on it (query/assumed_words.py): what each such word means, in one question
back; once the person answered it in this conversation, or where the knowledge names it,
it is read as given. Synthetic knowledge; the model is a fake."""

import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.documents.evidence import GivenRule
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import TermKnowledge, TermRef, TextForm
from core.query.answer import answer
from core.query.asked_outputs import AskedOutput
from core.query.asked_words import READER
from core.query.assumed_words import (
    READ_AS,
    assumed_asked,
    by_own_limits,
    person_said,
    read_as,
    unasked,
)
from core.query.computed_terms import ASKED_TOGETHER
from core.query.intent import tool_spec
from core.query.path import Path as LaterPath
from core.query.path import PathAnswer
from core.query.previous_answer import PreviousAnswer, following
from core.query.restricting_words import Restricting
from core.query.spec import (
    AlsoAsked,
    AssumedTerm,
    Condition,
    Derived,
    Dimension,
    Expression,
    Measure,
    MeasureCompare,
    QuerySpec,
    Stated,
)
from core.query.terms import term_from_option
from core.query.untold_values import given as was_given

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel, by_country, result_rows

AMOUNT = TermRef(table="dw.sales", column="amt")
KIND = TermRef(table="dw.sales", column="user_type_cd")
SERVER = TermRef(table="dw.sales", column="server_cd")


def guessed(*words: str, values: tuple[str, ...] = ()):
    refers = [AMOUNT.model_copy(update={"values": list(values)})]
    said = [AssumedTerm(term=w, meaning=f"{w}: read as amt", refers=refers) for w in words]
    return by_country(assumed_terms=said)


def asked(spec, answered=None):
    return answer(
        "큰 시장의 국가별 매출", SNAPSHOT, client=FakeModel(spec.model_dump(mode="json")),
        model_id="m", run_sql=lambda *_: result_rows(), today=date(2026, 9, 24),
        answered=answered,
    )  # fmt: skip


def test_a_word_read_by_the_writer_s_guess_is_asked_back_before_any_answer_rests_on_it():
    got = asked(guessed("큰 시장"))
    assert got.status == "needs_clarification" and got.rows == [] and not got.sql
    assert got.clarification is not None and got.clarification.kind == "term"
    assert got.clarification.term == "큰 시장" and not got.clarification.also
    assert got.clarification.question.startswith("'큰 시장'의 뜻이 지식에 없습니다.")
    # Answered in this conversation, it is read as the person said: the answer is given.
    told = asked(guessed("큰 시장"), answered=[{"term": "큰 시장", "meaning": "매출이 큰 나라"}])
    assert told.status == "answered" and told.clarification is None and told.rows


def test_several_guessed_words_are_asked_in_one_question_back_each_once():
    spec = assumed_asked(SNAPSHOT, guessed("큰 시장", "주력 국가", "큰 시장"), None)
    assert not spec.answerable and spec.clarify is not None
    assert spec.clarify.term == "큰 시장"
    assert spec.clarify.also == [AlsoAsked(term="주력 국가")]
    assert "'큰 시장', '주력 국가'" in spec.clarify.question
    # A word answered already is never asked again; the others are.
    again = assumed_asked(SNAPSHOT, guessed("큰 시장", "주력 국가"), [{"term": "큰 시장"}])
    assert again.clarify is not None and again.clarify.term == "주력 국가"
    assert again.clarify.also == []


def test_a_guessed_word_tied_to_some_values_reads_as_a_condition():
    spec = assumed_asked(SNAPSHOT, guessed("큰 시장", values=("KR", "JP")), None)
    assert spec.clarify is not None and spec.clarify.reads_as == "condition"
    assert assumed_asked(SNAPSHOT, guessed("큰 시장"), None).clarify.reads_as == "stored"


def test_a_word_the_knowledge_names_is_the_knowledge_s_never_asked():
    term = TermKnowledge(
        term="큰 시장", meaning="m", synonyms=["주력 국가"], source="s", added_by="a",
        added_at=datetime.now(UTC),
    )  # fmt: skip
    known = SNAPSHOT.model_copy(update={"terms": [*SNAPSHOT.terms, term]})
    assert unasked(known, guessed("큰 시장", "주력 국가"), None) == []
    metric = SNAPSHOT.metrics[0]
    by_label = guessed(metric.label, metric.name.upper())
    assert unasked(SNAPSHOT, by_label, None) == []
    documented = SNAPSHOT.model_copy()
    documented._document_definitions = [
        DocumentDefinition(word="Big Market", meaning="m", document_id="d")
    ]
    assert unasked(documented, guessed("big market"), None) == []


def test_a_word_the_knowledge_names_in_another_language_or_spelling_is_never_asked():
    def english(label: str, *synonyms: str) -> dict[str, TextForm]:
        form = TextForm(label=label, synonyms=[*synonyms], origin="generated", basis="b")
        return {"en": form}

    out_of_stock = DocumentDefinition(
        word="결품", meaning="m", document_id="d", i18n=english("Stockout")
    )
    documented = SNAPSHOT.model_copy()
    documented._document_definitions = [out_of_stock]
    said = guessed("stock-outs", "Stock Out", "stockout", "결품은")
    assert unasked(documented, said, None) == []
    # A longer word holding it is another word.
    [longer] = unasked(documented, guessed("stockout cost"), None)
    assert longer.term == "stockout cost"
    metric = SNAPSHOT.metrics[0]
    named = metric.model_copy(update={"i18n": english("Turnover", "takings")})
    in_english = SNAPSHOT.model_copy(update={"metrics": [named]})
    assert unasked(SNAPSHOT, guessed("turnover", "takings"), None) != []
    assert unasked(in_english, guessed("turnover", "takings"), None) == []


def test_a_word_of_the_document_s_own_statement_is_not_asked_of_who_never_said_it():
    """A rule given with the question says how its figure is computed in the document's words:
    the person asked for the figure, and cannot say what the document means by them."""
    given = SNAPSHOT.model_copy()
    given._document_rules = [
        {"kind": "metric", "about": "Handling time",
         "says": "Handling time runs from the notice date to the settlement date."}
    ]  # fmt: skip
    spec = guessed("settlement date")
    asked_for = person_said("Handling time by country in May?", None, None)
    assert unasked(given, spec, None, asked_for) == []
    # Said by the person, now or before, it is theirs to say what they mean by it.
    said = person_said("By settlement date, then?", [{"question": "Handling time?"}], None)
    before = person_said("And in June?", [{"question": "Claims by settlement date"}], None)
    replied = person_said("Handling time?", None, [{"term": "x", "meaning": "the settlement date"}])
    for words in (said, before, replied, None):
        assert [w.term for w in unasked(given, spec, None, words)] == ["settlement date"]
    # A word neither wrote is the writer's own: asked, as before.
    assert unasked(given, guessed("closing day"), None, asked_for) != []
    assert unasked(SNAPSHOT, spec, None, asked_for) != []


def test_a_column_named_in_brackets_beside_a_document_s_word_is_no_part_of_it():
    given = SNAPSHOT.model_copy()
    says = "Handling time runs from the notice date to the settlement date."
    given._document_rules = [{"kind": "metric", "about": "Handling time", "says": says}]
    asked_for = person_said("Handling time by country in May?", None, None)
    for beside in (
        "(stl_dt)",
        " (stl_dt)",
        " [stl_dt]",
        " (TAX_DT)",
        "\uff08stl_dt\uff09",
        "\u3010stl_dt\u3011",
    ):
        word = f"settlement date{beside}"
        assert unasked(given, guessed(word), None, asked_for) == [], word
        # The person's own word is theirs, whatever the writer adds to it.
        theirs = person_said("By settlement date, then?", None, None)
        assert [w.term for w in unasked(given, guessed(word), None, theirs)] == [word]
    # Of a word the document does not say, or brackets alone, nothing is the document's.
    for word in ("closing day (stl_dt)", "(stl_dt)"):
        assert unasked(given, guessed(word), None, asked_for), word
    # One the document writes in brackets itself is its own as it stands.
    given._document_rules = [{"kind": "metric", "about": "Handling time", "says": f"[Net] {says}"}]
    assert unasked(given, guessed("[Net]"), None, asked_for) == []


def test_a_document_s_word_is_its_own_in_each_language_its_statement_was_prepared_in():
    """The handbook is English and the question Korean: the writer names what a rule leaves
    out in the reader's language, which the person never said (2026-12-25)."""
    rule = GivenRule(
        kind="rule", bears_on="Jobs", says="Work on our own accounts is never counted."
    )
    rule.prepared = "ja:自社アカウントの作業は数えない。␟ko:자사 계정의 작업은 세지 않는다."
    given = SNAPSHOT.model_copy()
    given._document_rules = [rule]
    for word in ("자사 계정", "自社アカウント", "own accounts"):
        assert unasked(given, guessed(word), None, person_said("3월 작업 수는?", None, None)) == []
        # Theirs to say once they write it.
        assert unasked(given, guessed(word), None, person_said(f"{word}?", None, None)), word
    # One it does not say in any of them is the writer's own.
    asked_for = person_said("3월 작업 수는?", None, None)
    assert unasked(given, guessed("직접 고객"), None, asked_for)
    # The writer reads the statement alone.
    assert json.dumps(rule, ensure_ascii=False).count("계정") == 0


def test_a_person_s_own_word_is_asked_however_the_writer_spells_it():
    """The person wrote it, one or several, in one word or two, and a document only mentions
    it: what it means is still theirs to say."""
    for says, question, listed in (
        ("Large customer accounts are a desk's.", "Sales to large customers?", "large customer"),
        ("Re-leases of a unit are filed by its site.", "How many re leases in May?", "re-leases"),
        ("큰 고객은 별도로 관리한다.", "큰고객 매출은 얼마인가요?", "큰 고객"),
        ("신규고객 응대는 본사가 맡는다.", "신규 고객은 몇 명인가요?", "신규고객"),
        ("遅延 配送は本社が扱う。", "遅延配送は何件ですか?", "遅延 配送"),
    ):  # fmt: skip
        given = SNAPSHOT.model_copy()
        given._document_rules = [{"kind": "metric", "about": "Handling time", "says": says}]
        wrote = guessed(listed)
        assert unasked(given, wrote, None, person_said(question, None, None)), listed
        assert unasked(given, wrote, None, person_said("Sales?", [{"question": question}], None))
        assert not unasked(given, wrote, None, person_said("Handling time by country?", None, None))


def test_only_an_answer_resting_on_a_guess_is_asked():
    # A spec guessing nothing, or one asking back or refusing already, is left as it is.
    plain = by_country()
    assert assumed_asked(SNAPSHOT, plain, None) is plain
    refused = guessed("큰 시장").model_copy(update={"answerable": False})
    assert assumed_asked(SNAPSHOT, refused, None) is refused
    lacking = refused.model_copy(update={"refused_for": "data", "lacks": ["dw.sales.size"]})
    assert assumed_asked(SNAPSHOT, lacking, None) is lacking


@pytest.mark.parametrize("left", [{"unsupported": "한 칸의 목록"}, {"refused_for": "shape"}])
def test_a_guess_is_asked_before_the_calculation_is_left_to_another_path(left):
    """Another path that computes the figure takes the word for something by a guess of its own."""
    asked_of = []

    def direct(question, _seen, _periods):
        asked_of.append(question)
        return PathAnswer(status="answered", sql="SELECT 1", columns=["n"], rows=[["1"]])

    def given(spec, answered=None):
        return answer(
            "큰 시장의 국가별 매출",
            SNAPSHOT,
            client=FakeModel(spec.model_dump(mode="json")),
            model_id="m",
            run_sql=lambda *_: result_rows(),
            today=date(2026, 9, 24),
            answered=answered,
            later=[LaterPath("direct", direct)],
        )

    spec = guessed("큰 시장").model_copy(update={"answerable": False} | left)
    got = given(spec)
    assert got.status == "needs_clarification" and got.clarification.term == "큰 시장"
    assert asked_of == [] and got.fallthrough == []
    # Told what it means, the question goes on, and the word is not asked again.
    told = given(spec, [{"term": "큰 시장", "meaning": "매출이 큰 나라"}])
    assert (told.status, told.engine) == ("answered", "direct") and len(asked_of) == 1
    assert [f.kind for f in told.fallthrough] == ["shape"]
    # One that guesses nothing goes on at once.
    given(spec.model_copy(update={"assumed_terms": []}))
    assert len(asked_of) == 2


def left(word: str, meaning: str, **why) -> QuerySpec:
    """A spec that leaves the calculation to another path, its writer having read a word so."""
    guess = AssumedTerm(term=word, meaning=meaning, refers=[AMOUNT], needs_rule=True)
    why = {"answerable": False} | (why or {"refused_for": "shape"})
    return by_country(assumed_terms=[guess], **why)


def terms(spec: QuerySpec, *texts: str) -> list[str]:
    question, *before = texts
    said = person_said(question, [{"question": text} for text in before], None)
    return [w.term for w in unasked(SNAPSHOT, spec, None, said)]


def test_a_word_the_person_never_wrote_is_not_asked_where_no_figure_rests_on_it():
    """The path the question goes on to reads the question itself, where the word is not."""
    spec = left("큰 시장", "매출 500 이상인 나라")
    assert terms(spec, "국가별 매출을 목록으로 보여 줘") == []
    assert terms(spec, "큰 시장의 매출을 목록으로 보여 줘") == ["큰 시장"]
    assert terms(spec, "목록으로 보여 줘", "큰 시장의 매출은?") == ["큰 시장"]
    # Nothing tells what the person wrote.
    assert [w.term for w in unasked(SNAPSHOT, spec, None, None)] == ["큰 시장"]
    # Where this spec's figure rests on it, the person is told of nothing else.
    answers = spec.model_copy(update={"answerable": True, "refused_for": ""})
    assert terms(answers, "국가별 매출을 목록으로 보여 줘") == ["큰 시장"]


def test_no_word_is_asked_where_the_data_lacks_what_the_question_needs():
    """What the word means would not give it, whatever shape the calculation also has."""
    for why in ({"refused_for": "data"}, {"refused_for": "data", "unsupported": "한 칸의 목록"}):
        assert terms(left("큰 시장", "매출 500 이상인 나라", **why), "큰 시장의 매출은?") == []
    assert terms(left("큰 시장", "m", unsupported="한 칸의 목록"), "큰 시장의 매출은?")


EXPLAINED = {
    "the sentence before": (
        "큰 시장",
        "매출이 500 이상인 나라로 읽었다",
        "큰 시장은 매출 500 이상인 나라입니다. 큰 시장을 국가별로 모아서 보여 줘",
    ),
    "the clause before": (
        "큰 시장",
        "매출 500 이상인 나라",
        "매출 500 이상인 나라를 큰 시장이라고 할 때, 큰 시장은 몇 개인가요?",
    ),
    "in English": (
        "large markets",
        "Countries with sales of 500 or more",
        "Large markets are the countries with 500 or more in sales. List the large markets.",
    ),
    "in Japanese": (
        "大きな市場",
        "売上が1,000以上の国",
        "大きな市場は売上が1,000以上の国です。大きな市場は何か国ですか?",
    ),
    "an aside": (
        "large markets",
        "countries with sales of at least 500",
        "Sales by month in large markets (countries with sales of at least 500)?",
    ),
    "without a number": (
        "단골",
        "지난달에 주문이 있는 고객",
        "단골은 지난달에 주문이 있는 고객이에요. 단골이 가장 많은 나라는?",
    ),
}


@pytest.mark.parametrize("how", EXPLAINED)
def test_a_word_the_person_explains_as_they_ask_with_it_is_not_asked(how):
    word, meaning, question = EXPLAINED[how]
    for spec in (left(word, meaning), left(word, meaning, answerable=True, refused_for="")):
        assert terms(spec, question) == []
        assert terms(spec, f"{word}?", question) == []
        assert terms(spec, "그중 상위 3곳은?", question) == []  # what follows need not say it again
        # Another reading than theirs is the writer's own.
        other = spec.assumed_terms[0].model_copy(update={"meaning": "가장 최근에 가입한 7곳"})
        assert terms(spec.model_copy(update={"assumed_terms": [other]}), question) == [word]


@pytest.mark.parametrize(
    "question",
    [
        "큰 시장은 몇 개인가요?",
        "큰 시장의 매출은 얼마이고, 큰 시장의 고객은 몇 명인가요?",
        # The number is of something else, or another number.
        "큰 시장은 몇 개인가요? 매출 500 이상인 나라는요?",
        "큰 시장은 매출 300 이상인 나라입니다. 큰 시장은 몇 개인가요?",
        # Said once, with what it is asked with.
        "큰 시장 중 매출 500 이상인 나라는?",
    ],
)
def test_a_word_said_twice_or_beside_a_number_is_still_theirs_to_explain(question):
    assert terms(left("큰 시장", "매출 500 이상인 나라"), question) == ["큰 시장"]


def test_the_question_back_is_said_in_the_reader_s_language():
    token = READER.set("en")
    try:
        one = assumed_asked(SNAPSHOT, guessed("big markets"), None)
        two = assumed_asked(SNAPSHOT, guessed("big markets", "key countries"), None)
    finally:
        READER.reset(token)
    assert one.clarify.question.startswith("The knowledge does not define 'big markets'.")
    assert "'big markets', 'key countries'" in two.clarify.question


def named(word: str, *could_be: TermRef, refers: TermRef = AMOUNT, **extra) -> QuerySpec:
    """A spec whose writer read a word as another name of something the data holds."""
    guess = AssumedTerm(
        term=word, meaning=f"{word}: read so", refers=[refers], needs_rule=False,
        could_be=[*could_be],
    )  # fmt: skip
    return by_country(assumed_terms=[guess], **extra)


def labelled(**labels: str):
    """SNAPSHOT with a label on some columns of its sales and its servers."""
    tables = [
        t.model_copy(
            update={
                "columns": [
                    c.model_copy(update={"label": labels.get(f"{t.name}_{c.name}", c.label)})
                    for c in t.columns
                ]
            }
        )
        for t in SNAPSHOT.tables
    ]
    return SNAPSHOT.model_copy(update={"tables": tables})


ASKED_FOR = person_said("거래액은 국가별로 얼마인가요?", None, None)


def test_a_name_that_could_be_nothing_else_is_read_and_said_with_the_answer():
    """Asked back what they mean by it, the person can only say the word again."""
    got = asked(named("큰 시장"))
    assert got.status == "answered" and got.rows and got.clarification is None
    assert got.spec is not None and [w.term for w in got.spec.assumed_terms] == ["큰 시장"]
    # Said beside its figures, wherever the answer is read.
    [said] = [n for n in got.notes if n.code == READ_AS]
    assert said.params == {"word": "큰 시장", "meaning": "큰 시장: read so"}


def test_only_a_word_read_by_a_guess_and_asked_of_no_one_is_said_so():
    [said] = read_as(SNAPSHOT, named("큰 시장"), None)
    assert (said.code, said.params["word"]) == (READ_AS, "큰 시장")
    # Not one the person said the meaning of, one the knowledge names, one asked back, nor
    # any word of a question asked back or refused.
    assert read_as(SNAPSHOT, named("큰 시장"), [{"term": "큰 시장", "meaning": "m"}]) == []
    assert read_as(SNAPSHOT, named(SNAPSHOT.metrics[0].label), None) == []
    assert read_as(SNAPSHOT, named("큰 시장", KIND), None) == []
    assert read_as(SNAPSHOT, guessed("큰 시장"), None) == []
    refused = named("큰 시장").model_copy(update={"answerable": False})
    assert read_as(SNAPSHOT, refused, None) == []


def test_the_review_reads_the_answer_without_the_writer_s_word_for_its_own_guess():
    """As the spec it reads leaves the guess out: it judges the SQL by the question."""

    class Both(FakeModel):
        """The writer's spec, then a review that finds it right."""

        reviewed: str = ""

        def converse(self, **request):
            [tool] = [t for t in request["toolConfig"]["tools"] if "toolSpec" in t]
            if tool["toolSpec"]["name"] != "record_review":
                return super().converse(**request)
            Both.reviewed = json.dumps(request["messages"], ensure_ascii=False)
            use = {"name": "record_review", "toolUseId": "r", "input": {"answers": True}}
            return {"output": {"message": {"content": [{"toolUse": use}]}}, "usage": {}}

    got = answer(
        "큰 시장의 국가별 매출", SNAPSHOT,
        client=Both(named("큰 시장").model_dump(mode="json")), model_id="m",
        run_sql=lambda *_: result_rows(), today=date(2026, 9, 24), check=True,
    )  # fmt: skip
    assert got.status == "answered" and [n.code for n in got.notes].count(READ_AS) == 1
    assert "read_as" in Both.reviewed and "read so" not in Both.reviewed


def test_a_word_someone_has_to_set_a_rule_for_is_asked_whatever_it_is_read_as():
    rule = named("큰 시장").assumed_terms[0].model_copy(update={"needs_rule": True})
    spec = assumed_asked(SNAPSHOT, by_country(assumed_terms=[rule]), None)
    assert spec.clarify is not None and spec.clarify.options == []
    assert spec.clarify.question.startswith("'큰 시장'의 뜻이 지식에 없습니다.")
    # What else it could be is no way of setting its rule: none is offered as one.
    wider = rule.model_copy(update={"could_be": [KIND]})
    assert assumed_asked(SNAPSHOT, by_country(assumed_terms=[wider]), None).clarify.options == []
    # A spec written before its writer was asked says nothing of it: asked, as before.
    assert [w.term for w in unasked(SNAPSHOT, guessed("큰 시장"), None)] == ["큰 시장"]


def read_as_no_column(word: str, *refers: TermRef, could_be: tuple[TermRef, ...] = ()) -> QuerySpec:
    guess = named(word, *could_be).assumed_terms[0].model_copy(update={"refers": [*refers]})
    return by_country(assumed_terms=[guess])


def test_a_name_read_as_nothing_the_catalog_holds_is_asked():
    for refers in (
        TermRef(table="dw.sales", column="no_such_column"),
        TermRef(table="dw.nowhere", column="amt"),
        TermRef(table="dw.nowhere"),
    ):
        spec = read_as_no_column("거래액", refers)
        assert [w.term for w in unasked(SNAPSHOT, spec, None, ASKED_FOR)] == ["거래액"], refers


@pytest.mark.parametrize("refers", [(), (TermRef(table="dw.sales"),)])
def test_a_name_no_one_column_holds_is_read_where_its_writer_saw_nothing_else_it_could_be(refers):
    """A figure a document computes, the rows of one kind, a table's own rows: the person can
    only say the word again."""
    spec = read_as_no_column("거래액", *refers)
    assert unasked(SNAPSHOT, spec, None, ASKED_FOR) == []
    [said] = read_as(SNAPSHOT, spec, None, ASKED_FOR)
    assert said.params == {"word": "거래액", "meaning": "거래액: read so"}
    # One it could be instead, by its writer's word or a column's own label, is asked.
    other = read_as_no_column("거래액", *refers, could_be=(AMOUNT,))
    assert [w.term for w in unasked(SNAPSHOT, other, None, ASKED_FOR)] == ["거래액"]
    known = labelled(sales_amt="거래액")
    assert [w.term for w in unasked(known, spec, None, ASKED_FOR)] == ["거래액"]
    # So is one that needs a rule, or whose writer was never asked.
    for needs_rule in (True, None):
        guess = spec.assumed_terms[0].model_copy(update={"needs_rule": needs_rule})
        assert unasked(SNAPSHOT, by_country(assumed_terms=[guess]), None, ASKED_FOR)


def read_so(meaning: str, *refers: TermRef, term: str = "거래액", **extra) -> QuerySpec:
    """The word read as `meaning`, which its writer says could be the amount of a sale too."""
    [guess] = read_as_no_column(term, *refers, could_be=(AMOUNT,)).assumed_terms
    return by_country(assumed_terms=[guess.model_copy(update={"meaning": meaning, **extra})])


def documented(*defined: DocumentDefinition):
    given = SNAPSHOT.model_copy()
    given._document_definitions = [*defined]
    return given


def test_a_name_read_as_what_is_defined_already_is_read_and_said_whatever_else_it_could_be():
    """A document, the knowledge or the person has said what it means: asked again, the person
    can only point at it ("delay" as the glossary's "Days Overdue")."""
    form = TextForm(label="Settled Sales", synonyms=[], origin="generated", basis="b")
    by_document = documented(
        DocumentDefinition(
            word="확정 매출 (CTV)", meaning="m", document_id="d", i18n={"en": form}
        )
    )  # fmt: skip
    for meaning in (
        "용어집의 확정매출로 읽음",
        "읽은 뜻: CTV",
        "Read as the glossary's settled sales, less refunds",
    ):
        spec = read_so(meaning)
        assert [w.term for w in unasked(SNAPSHOT, spec, None, ASKED_FOR)] == ["거래액"], meaning
        assert unasked(by_document, spec, None, ASKED_FOR) == [], meaning
        [note] = read_as(by_document, spec, None, ASKED_FOR)
        assert note.params == {"word": "거래액", "meaning": meaning}

    term = TermKnowledge(
        term="순매출", meaning="m", synonyms=["실매출"], source="s", added_by="a",
        added_at=datetime.now(UTC), i18n={"en": form},
    )  # fmt: skip
    known = SNAPSHOT.model_copy(update={"terms": [*SNAPSHOT.terms, term]})
    for meaning in ("순매출과 같은 수", "실매출", "the settled sales"):
        assert unasked(SNAPSHOT, read_so(meaning), None, ASKED_FOR), meaning
        assert unasked(known, read_so(meaning), None, ASKED_FOR) == [], meaning

    told = [{"term": "수익률", "meaning": "거래액에서 원가를 빼고 거래액으로 나눈 값"}]
    said = person_said("국가별 거래액과 수익률은?", None, told)
    spec = read_so("말씀하신 수익률이 나누는 금액")
    assert unasked(SNAPSHOT, spec, None, said) and not unasked(SNAPSHOT, spec, told, said)


def test_what_is_defined_already_settles_no_word_that_is_read_as_anything_more():
    ctv = documented(DocumentDefinition(word="확정 매출", meaning="m", document_id="d"))
    by_it = "용어집의 확정 매출"

    def asks(spec: QuerySpec, person=ASKED_FOR) -> bool:
        return bool(unasked(ctv, spec, None, person))

    assert not asks(read_so(by_it))
    # Tied to a column, it is that column: one it could be instead is asked.
    assert asks(read_so(by_it, KIND)) and asks(read_so(by_it, TermRef(table="dw.sales")))
    # One that needs a rule is the person's to set, whatever its writer read it as.
    assert asks(read_so(by_it, needs_rule=True)) and asks(read_so(by_it, needs_rule=None))
    # A name the word itself says is no reading of it.
    big = person_said("확정 매출이 큰 국가는?", None, None)
    assert asks(read_so("확정 매출이 큰 국가: 상위 셋", term="확정 매출이 큰 국가"), big)
    # A longer word that only holds the name is another word.
    assert asks(read_so("미확정매출액의 합계"))


def test_a_table_read_is_known_by_its_key_wherever_that_is_written():
    """The servers, read as their table: the code a sale names its server by is no other one."""

    def keyed(**labels: str):
        known = labelled(**labels)
        key = {"key_columns": ["game_id", "server_cd"]}
        tables = [t.model_copy(update=key if t.id == "meta.server" else {}) for t in known.tables]
        return known.model_copy(update={"tables": tables})

    said = person_said("서버는 국가별로 몇 대인가요?", None, None)
    servers = read_as_no_column("서버", TermRef(table="meta.server"))
    codes = {"sales_server_cd": "서버", "server_server_cd": "서버"}
    assert unasked(keyed(**codes), servers, None, said) == []
    # Nor is it where the name of a server is said beside the table.
    name = TermRef(table="meta.server", column="server_nm")
    named_too = read_as_no_column("서버", TermRef(table="meta.server"), name)
    assert unasked(keyed(**codes), named_too, None, said) == []
    alone = read_as_no_column("서버", name)
    assert [w.term for w in unasked(keyed(**codes), alone, None, said)] == ["서버"]
    # Another column of it, or of a table it is joined to by nothing, is another thing.
    for other in ({"server_server_nm": "서버"}, {"sales_user_type_cd": "서버"}):
        known = keyed(**codes, **other)
        assert [w.term for w in unasked(known, servers, None, said)] == ["서버"], other


@pytest.mark.parametrize(
    ("language", "question"),
    [
        ("ko", "'거래처'은(는) 다음 중 무엇을 말하나요?"),
        ("en", "Which of these do you mean by '거래처'?"),
        ("ja", "「거래처」は次のどれを指しますか?"),
    ],
)
def test_a_name_that_could_be_another_thing_is_asked_with_what_it_could_be(language, question):
    known = labelled(sales_user_type_cd="고객 구분", sales_server_cd="서버")
    spec = named("거래처", SERVER, refers=KIND)
    token = READER.set(language)
    try:
        asking = assumed_asked(known, spec, None).clarify
    finally:
        READER.reset(token)
    assert asking is not None and asking.question == question
    assert asking.kind == "term" and asking.term == "거래처"
    # What it was read as first, each picked as the column it is.
    assert [(o.label, o.meaning, o.refers) for o in asking.options] == [
        ("고객 구분", "거래처: 고객 구분", [KIND]),
        ("서버", "거래처: 서버", [SERVER]),
    ]


def test_a_value_that_could_be_another_is_asked_with_both():
    new = KIND.model_copy(update={"values": ["NEW"]})
    either = KIND.model_copy(update={"values": ["NEW", "BACK"]})
    asking = assumed_asked(SNAPSHOT, named("새 손님", either, refers=new), None).clarify
    assert asking is not None and asking.reads_as == "condition"
    assert [o.label for o in asking.options] == ["user_type_cd: NEW", "user_type_cd: NEW, BACK"]
    assert [o.refers for o in asking.options] == [[new], [either]]
    # The same values said again are no other.
    again = KIND.model_copy(update={"values": ["BACK", "NEW"]})
    assert unasked(SNAPSHOT, named("새 손님", again, refers=either), None) == []


def test_what_the_catalog_does_not_hold_is_no_other_thing_a_name_could_be():
    nowhere = [TermRef(table="dw.sales", column="no_such_column"), TermRef(table="dw.sales")]
    assert unasked(SNAPSHOT, named("거래액", *nowhere, AMOUNT), None) == []


def test_a_name_another_column_s_own_label_says_is_asked_though_its_writer_saw_no_other():
    known = labelled(sales_user_type_cd="회원 상태", sales_server_cd="서버 상태")
    asking = assumed_asked(known, named("상태", refers=KIND), None).clarify
    assert asking is not None
    assert [o.label for o in asking.options] == ["회원 상태", "서버 상태"]
    # A label that says less than the word, or runs it into another, does not say it.
    for word in ("접속 상태", "상"):
        assert unasked(known, named(word, refers=KIND), None) == [], word
    # Nor is one read as some of a column's values any other column.
    new = KIND.model_copy(update={"values": ["NEW"]})
    assert unasked(known, named("상태", refers=new), None) == []


def test_two_of_one_label_are_told_apart_by_the_table_each_is_of():
    known = labelled(sales_user_type_cd="상태", server_server_nm="상태")
    asking = assumed_asked(known, named("상태", refers=KIND), None).clarify
    assert asking is not None
    assert [o.label for o in asking.options] == ["sales · 상태", "server · 상태"]


def test_the_other_end_of_a_relationship_is_the_same_thing_said_twice():
    known = labelled(sales_server_cd="서버", server_server_cd="서버", server_server_nm="서버 이름")
    guess = named("서버", refers=SERVER)
    # The name of the server is another thing than its code; the code it is joined by is not.
    asking = assumed_asked(known, guess, None).clarify
    assert asking is not None and [o.label for o in asking.options] == ["서버", "서버 이름"]
    joined = labelled(sales_server_cd="서버", server_server_cd="서버")
    assert unasked(joined, guess, None) == []


def test_several_columns_read_together_are_asked_as_one_word_with_no_choice():
    """No one of them is the reading, so none is offered as it."""
    both = named("거래처", AMOUNT, refers=KIND).assumed_terms[0]
    both = both.model_copy(update={"refers": [KIND, SERVER]})
    asking = assumed_asked(SNAPSHOT, by_country(assumed_terms=[both]), None).clarify
    assert asking is not None and asking.options == []
    assert asking.question.startswith("'거래처'의 뜻이 지식에 없습니다.")


def test_at_most_four_ways_are_offered_and_several_words_are_asked_with_none():
    every = [
        TermRef(table="dw.sales", column=c)
        for c in ("payment_time", "country_cd", "game_id", "guid", "expt_yn")
    ]
    asking = assumed_asked(SNAPSHOT, named("거래처", *every, refers=KIND), None).clarify
    assert asking is not None and len(asking.options) == 4
    assert asking.options[0].label == "user_type_cd"
    first = named("거래처", SERVER, refers=KIND).assumed_terms
    second = named("거래액", KIND).assumed_terms
    together = assumed_asked(SNAPSHOT, by_country(assumed_terms=[*first, *second]), None).clarify
    assert together is not None and together.options == []
    assert together.also == [AlsoAsked(term="거래액")]


def test_a_name_the_person_never_wrote_is_not_asked_of_them():
    """The writer's own word for what a rule or a figure reads: shown with the answer."""
    spec = named("외부 대행비", KIND)
    assert unasked(SNAPSHOT, spec, None, ASKED_FOR) == []
    theirs = person_said("외부대행비는 국가별로 얼마인가요?", None, None)
    assert [w.term for w in unasked(SNAPSHOT, spec, None, theirs)] == ["외부 대행비"]
    # Unknown who wrote it, it is theirs.
    assert unasked(SNAPSHOT, spec, None, None)
    # One that needs a rule is asked, whoever's word it is.
    rule = spec.assumed_terms[0].model_copy(update={"needs_rule": True})
    assert unasked(SNAPSHOT, by_country(assumed_terms=[rule]), None, ASKED_FOR)


def before(spec: QuerySpec, question: str = "국가별 거래액은?") -> PreviousAnswer:
    return PreviousAnswer(question=question, engine="spec", sql="SELECT 1", spec=spec)


PAID = Condition(table="dw.sales", column="payment_time", op="is null")
UNPAID = TermRef(table="dw.sales", column="payment_time")


def test_a_word_read_as_the_answer_before_read_it_is_not_asked_again():
    """The person saw what it was read as and went on from it."""
    spec = named("미수", AMOUNT, refers=UNPAID, filters=[PAID])
    assert unasked(SNAPSHOT, spec, None, person_said("미수는?", None, None))
    with following(before(by_country(filters=[PAID]))):
        assert unasked(SNAPSHOT, spec, None, person_said("미수는?", None, None)) == []
    # Read otherwise than it did, by nothing of it, or with no spec to look at, it is asked.
    kept = PAID.model_copy(update={"op": "is not null"})
    for other in (by_country(filters=[kept]), by_country()):
        with following(before(other)):
            assert unasked(SNAPSHOT, spec, None), other.filters
    with following(PreviousAnswer(question="q", engine="direct", sql="SELECT 1")):
        assert unasked(SNAPSHOT, spec, None)
    # A figure's own condition, a breakdown and a figure are read the same way too.
    figure = Measure(table="dw.sales", aggregation="sum", column="amt", label="금액")
    owned = figure.model_copy(update={"filters": [PAID]})
    with following(before(by_country(measures=[owned]))):
        assert unasked(SNAPSHOT, spec, None) == []
        assert unasked(SNAPSHOT, named("거래액", KIND, measures=[figure]), None) == []
        assert unasked(SNAPSHOT, named("거래액", KIND, measures=[figure], filters=[
            Condition(table="dw.sales", column="amt", op=">", value="0")
        ]), None)  # fmt: skip


def test_a_breakdown_and_a_computed_figure_are_read_as_the_answer_before_read_them():
    kind = Dimension(table="dw.sales", column="user_type_cd", label="구분")
    by_kind = by_country(dimensions=[kind])
    word = named("거래처", SERVER, refers=KIND).assumed_terms
    now = by_kind.model_copy(update={"assumed_terms": word})
    with following(before(by_kind)):
        assert unasked(SNAPSHOT, now, None) == []
    with following(before(by_country())):
        assert unasked(SNAPSHOT, now, None)
    # A figure whose formula reads the column reads it as much as one of the column alone.
    half = Expression.model_validate(
        {"op": "/", "left": {"column": "dw.sales.amt"}, "right": {"number": 2}}
    )
    figure = Measure(table="dw.sales", aggregation="sum", expression=half, label="절반")
    whole = Measure(table="dw.sales", aggregation="sum", column="amt", label="금액")
    now = named("거래액", KIND, measures=[figure])
    with following(before(by_country(measures=[figure]))):
        assert unasked(SNAPSHOT, now, None) == []
    with following(before(by_country(measures=[whole]))):
        assert unasked(SNAPSHOT, now, None)


def test_a_word_the_spec_reads_nothing_by_was_not_read_before():
    """Listed as read and nowhere in the query, it is the person's to say."""
    with following(before(by_country())):
        assert unasked(SNAPSHOT, named("미수", AMOUNT, refers=UNPAID), None)


def test_a_rule_said_first_now_is_not_one_the_answer_before_read():
    """Of "the large ones", after a figure the answer before showed, that figure is no rule."""
    figure = Measure(table="dw.sales", aggregation="sum", column="amt", label="금액")
    guess = named("큰 시장").assumed_terms[0].model_copy(update={"needs_rule": True})
    spec = by_country(measures=[figure], assumed_terms=[guess])
    with following(before(by_country(measures=[figure]))):
        assert [w.term for w in unasked(SNAPSHOT, spec, None)] == ["큰 시장"]
    # Said in the question before, whose answer read it so, it was seen and gone on from.
    with following(before(by_country(measures=[figure]), "큰 시장의 국가별 거래액은?")):
        assert unasked(SNAPSHOT, spec, None) == []


WHO, DAY, PAID_AT, EXCLUDED = (
    TermRef(table="dw.sales", column=c) for c in ("guid", "base_dt", "payment_time", "expt_yn")
)
PER_HEAD = person_said("객단가는 국가별로 얼마인가요?", None, None)


def read_by(word: str, *refers: TermRef, **extra) -> QuerySpec:
    """A spec whose writer calls a word another name of what some columns hold."""
    guess = named(word).assumed_terms[0].model_copy(update={"refers": [*refers]})
    return by_country(assumed_terms=[guess], **extra)


def per_head(label: str = "객단가") -> list[Measure]:
    """What was paid, how many paid, and the one number of the two."""
    paid = Measure(table="dw.sales", aggregation="sum", column="amt", label="결제액")
    payers = Measure(table="dw.sales", aggregation="count_distinct", column="guid", label="결제자")
    return [paid, payers, Measure(derive=Derived(op="ratio", of=0, other=1), label=label)]


def words_asked(snapshot, spec: QuerySpec, person=PER_HEAD) -> list[tuple[str, str]]:
    """Each word asked back, with what it is asked as."""
    asking = assumed_asked(snapshot, spec, None, person).clarify
    if asking is None:
        return []
    return [(w.term, w.reads_as) for w in (asking, *asking.also)]


@pytest.mark.parametrize(
    ("language", "opens", "take"),
    [
        ("ko", "'객단가'의 뜻이 지식에 없습니다.", "이렇게 보기"),
        ("en", "The knowledge does not define '객단가'.", "Read it this way"),
        ("ja", "「객단가」の意味はナレッジにありません。", "この読み方にする"),
    ],
    ids=["ko", "en", "ja"],
)
def test_a_name_read_by_a_formula_of_its_writer_s_is_asked_with_that_reading(language, opens, take):
    """Of the eleven answers three BIRD-Interact runs gave on such a reading, two were right."""
    spec = read_by("객단가", WHO, AMOUNT, measures=per_head())
    token = READER.set(language)
    try:
        asking = assumed_asked(SNAPSHOT, spec, None, PER_HEAD).clarify
    finally:
        READER.reset(token)
    assert asking is not None and (asking.kind, asking.term) == ("term", "객단가")
    assert asking.question.startswith(opens) and asking.reads_as == "computed"
    [way] = asking.options
    assert (way.label, way.description) == (take, "객단가: read so")
    # Picked, it is the person's word for what the writer read it as, and no document's.
    taught = term_from_option(asking, way, source="conversation:c", added_by="u")
    assert (taught.meaning, taught.refers) == ("객단가: 객단가: read so", [AMOUNT, WHO])
    assert taught.held is None and taught.assumption is None and taught.documents == []
    # Asked, it is said beside no answer.
    assert read_as(SNAPSHOT, spec, None, PER_HEAD) == []


def test_the_answer_path_asks_it_with_that_reading_and_answers_once_it_is_said():
    spec = read_by("큰 시장", AMOUNT, WHO, measures=per_head("큰 시장"))
    got = asked(spec)
    assert got.status == "needs_clarification" and got.rows == [] and not got.sql
    assert got.clarification is not None and got.clarification.reads_as == "computed"
    assert got.clarification.question.startswith("'큰 시장'의 뜻이 지식에 없습니다.")
    assert [o.description for o in got.clarification.options] == ["큰 시장: read so"]
    told = asked(spec, answered=[{"term": "큰 시장", "meaning": "결제액 나누기 결제자"}])
    assert told.status == "answered" and told.clarification is None and told.rows


def test_a_name_read_as_several_things_each_shown_by_itself_is_read_and_said():
    [paid, payers, each] = per_head()
    word = person_said("결제 현황과 객단가는?", None, None)
    apart = read_by("결제 현황", AMOUNT, WHO, measures=[paid, payers])
    assert words_asked(SNAPSHOT, apart, word) == []
    [said] = read_as(SNAPSHOT, apart, None, word)
    assert said.params["word"] == "결제 현황"
    # Beside a number of both that is shown for another word, it is still each of them.
    shown = [
        AskedOutput(asked="결제 현황", column="결제액"),
        AskedOutput(asked="현황", column="결제자"),
        AskedOutput(asked="객단가", column="객단가"),
    ]
    both = read_by("결제 현황", AMOUNT, WHO, measures=[paid, payers, each], outputs=shown)
    assert words_asked(SNAPSHOT, both, word) == []
    # Shown for it, or for no word the writer says, that number is its reading.
    for outputs in ([shown[0], shown[1].model_copy(update={"column": "객단가"})], [shown[2]], []):
        spec = both.model_copy(update={"outputs": outputs})
        assert words_asked(SNAPSHOT, spec, word) == [("결제 현황", "computed")], outputs


def test_a_word_that_says_each_column_of_its_number_is_the_person_s_own_rule():
    known = labelled(sales_amt="결제액", sales_guid="결제자")
    english = {
        "amt": TextForm(label="Paid amount", synonyms=["takings"], origin="generated", basis="b"),
        "guid": TextForm(label="Payers", synonyms=["buyers"], origin="generated", basis="b"),
    }
    [sales, *others] = SNAPSHOT.tables
    columns = [
        c.model_copy(update={"i18n": {"en": english[c.name]} if c.name in english else {}})
        for c in sales.columns
    ]
    translated = SNAPSHOT.model_copy(
        update={"tables": [sales.model_copy(update={"columns": columns}), *others]}
    )
    for snapshot, word in (
        (known, "결제자 대비 결제액"),
        (translated, "paid amount over payers"),
        (translated, "takings of all buyers"),
        (SNAPSHOT, "amt by guid"),
    ):
        spec = read_by(word, AMOUNT, WHO, measures=per_head(word))
        assert words_asked(snapshot, spec, person_said(f"{word}?", None, None)) == [], word
    # One that says one of them, the other only its writer's, is not.
    for snapshot, word in ((known, "1인당 결제액"), (translated, "takings a head")):
        spec = read_by(word, AMOUNT, WHO, measures=per_head(word))
        said = person_said(f"{word}?", None, None)
        assert words_asked(snapshot, spec, said) == [(word, "computed")], word


def test_a_word_said_once_says_one_column_however_many_are_labelled_so():
    """ "Risk score", of two columns labelled "score", or of one labelled so and one "risk
    score": what makes one number of the two is its writer's to say."""
    for labels in (("점수", "점수"), ("점수", "위험 점수")):
        known = labelled(sales_amt=labels[0], sales_guid=labels[1])
        spec = read_by("위험 점수", AMOUNT, WHO, measures=per_head("위험 점수"))
        said = person_said("위험 점수는?", None, None)
        assert words_asked(known, spec, said) == [("위험 점수", "computed")], labels
    # Each said in words of its own, in either order, the number is the person's.
    known = labelled(sales_amt="신용 점수", sales_guid="위험 점수")
    for word in ("신용 점수와 위험 점수의 차이", "위험 점수 대비 신용 점수"):
        spec = read_by(word, AMOUNT, WHO, measures=per_head(word))
        assert words_asked(known, spec, person_said(f"{word}는?", None, None)) == [], word


def test_two_dates_are_the_ends_of_one_length_of_time_and_no_rule():
    lasted = Expression.model_validate(
        {
            "elapsed": {
                "unit": "day",
                "start": {"column": {"table": "dw.sales", "column": "base_dt"}},
                "end": {"column": {"table": "dw.sales", "column": "payment_time"}},
            }
        }
    )
    took = Measure(table="dw.sales", aggregation="avg", expression=lasted, label="걸린 날")
    said = person_said("처리 기간은 며칠인가요?", None, None)
    spec = read_by("처리 기간", DAY, PAID_AT, measures=[took])
    assert words_asked(SNAPSHOT, spec, said) == []
    kept = [
        Condition(table="dw.sales", column=c, op="is not null")
        for c in (DAY.column, PAID_AT.column)
    ]
    record = Restricting(words="처리 기간", by=["dw.sales.base_dt", "dw.sales.payment_time"])
    assert (
        words_asked(
            SNAPSHOT, read_by("처리 기간", DAY, PAID_AT, filters=kept, restricting=[record]), said
        )
        == []
    )
    # Beside something else each is still by itself, and so are the rows they keep.
    paid = Measure(table="dw.sales", aggregation="sum", column="amt", label="결제액")
    spec = read_by("처리 기간", DAY, PAID_AT, AMOUNT, measures=[took, paid])
    assert words_asked(SNAPSHOT, spec, said) == []
    spec = read_by("처리 기간", DAY, PAID_AT, AMOUNT, filters=kept, restricting=[record])
    assert words_asked(SNAPSHOT, spec, said) == []
    # A number of that length and something else is one of two things.
    a_day = Expression.model_validate(
        {
            "op": "/",
            "left": {"column": {"table": "dw.sales", "column": "amt"}},
            "right": lasted.model_dump(mode="json"),
        }
    )
    rate = took.model_copy(update={"expression": a_day})
    spec = read_by("처리 기간", DAY, PAID_AT, AMOUNT, measures=[rate])
    assert words_asked(SNAPSHOT, spec, said) == [("처리 기간", "computed")]


GOOD = person_said("알짜 고객의 국가별 매출은?", None, None)


def kept_by(*by: str, words: str = "알짜 고객", refers=(AMOUNT, EXCLUDED), **extra) -> QuerySpec:
    """A spec whose writer calls some rows by another name, and says what it keeps them by."""
    record = Restricting(words=words, by=[*by])
    return read_by("알짜 고객", *refers, restricting=[record], **extra)


def test_rows_kept_by_several_columns_at_once_are_a_rule_of_their_writer_s():
    both = ("dw.sales.amt", "sales.expt_yn")
    for words in ("알짜 고객", "알짜", "국가별 알짜 고객"):
        spec = kept_by(*both, words=words)
        assert words_asked(SNAPSHOT, spec, GOOD) == [("알짜 고객", "condition")], words
    asking = assumed_asked(SNAPSHOT, kept_by(*both), None, GOOD).clarify
    assert asking is not None and [o.refers for o in asking.options] == [[AMOUNT, EXCLUDED]]
    # By one of the columns it was read as, however often it is said, it is one name.
    for by in (both[:1], ("amt", "dw.sales.amt"), ("no_such_column",), ()):
        assert words_asked(SNAPSHOT, kept_by(*by), GOOD) == [], by
    # What another word of the question keeps is no reading of this one, nor is a blank one.
    for words in ("큰 시장", " "):
        assert words_asked(SNAPSHOT, kept_by(*both, words=words), GOOD) == [], words


def test_a_column_said_without_its_table_is_one_though_two_tables_have_it():
    server = kept_by("server_cd", refers=(SERVER, AMOUNT))
    assert words_asked(SNAPSHOT, server, GOOD) == []
    assert words_asked(SNAPSHOT, kept_by("server_cd", "amt", refers=(SERVER, AMOUNT)), GOOD)


def test_rows_kept_by_what_another_word_is_defined_as_are_a_rule_of_their_writer_s():
    """ "Potential financial strain", read as the "signs of financial hardship" the person had
    defined: whether the two are one is theirs to say."""
    # Another word of the knowledge, by its label, or one the spec reads as the person told it.
    metric = SNAPSHOT.metrics[0].label
    for spec in (
        kept_by("우량 고객", used_terms=["우량 고객"]),
        kept_by("우량 고객", used_terms=["우량 고객"], refers=()),
        kept_by(metric.upper()),
    ):
        assert words_asked(SNAPSHOT, spec, GOOD) == [("알짜 고객", "condition")]
    # Its own definition is no other word's, nor is a name nothing defines.
    for spec in (kept_by("알짜 고객", used_terms=["알짜 고객"]), kept_by("우량 고객")):
        assert words_asked(SNAPSHOT, spec, GOOD) == []


@pytest.mark.parametrize(
    ("word", "name"),
    [
        ("Vendor Network Centrality", "VNC score"),
        ("VNC", "Vendor Network Centrality score"),
        ("average revenue per paying user", "ARPPU (monthly)"),
    ],
)
def test_a_definition_named_by_the_word_s_initials_is_its_own_and_no_rule_of_the_writer_s(
    word, name
):
    said = person_said(f"How many vendors have a {word} above 50?", None, None)
    guess = read_by(word, AMOUNT, WHO).assumed_terms
    record = Restricting(words=word, by=[name])
    for given in (
        {"used_terms": [name], "restricting": [record]},
        {"restricting": [record]},
        {"used_terms": [name], "measures": per_head(word)},
    ):
        spec = by_country(assumed_terms=guess, **given)
        assert words_asked(SNAPSHOT, spec, said) == [], given
    # So is a figure's of the knowledge, which the spec need not say it used.
    figure = SNAPSHOT.metrics[0].model_copy(update={"label": name})
    known = SNAPSHOT.model_copy(update={"metrics": [figure, *SNAPSHOT.metrics[1:]]})
    spec = by_country(assumed_terms=guess, restricting=[record])
    assert words_asked(known, spec, said) == []
    # Letters of no capitals are a word of their own, and other initials another name's.
    for other in (name.lower() if name.startswith(("VNC", "ARPPU")) else "vnc x", "SBR score"):
        spec = by_country(
            assumed_terms=guess,
            used_terms=[other],
            restricting=[Restricting(words=word, by=[other])],
        )
        assert words_asked(SNAPSHOT, spec, said) == [(word, "condition")], other


def test_a_name_read_as_one_column_is_one_whatever_its_rows_are_kept_by():
    """A record of a longer word ("active customers of the desk") tells of more than this one."""
    both = ("dw.sales.amt", "dw.sales.expt_yn")
    assert words_asked(SNAPSHOT, kept_by(*both, refers=(EXCLUDED,)), GOOD) == []


def from_500(word: str = "큰 거래", op: str = ">=", value="500", **extra) -> QuerySpec:
    """The sales of an amount or more, by a word whose writer calls it another name of theirs."""
    count = Measure(table="dw.sales", aggregation="count", label="건수")
    limit = Condition(table="dw.sales", column="amt", op=op, value=value)
    return named(word, **({"measures": [count], "dimensions": [], "filters": [limit]} | extra))


def limits(spec: QuerySpec, question: str = "큰 거래는 몇 건이야?", known=SNAPSHOT, told=()):
    """The words found to be kept by a limit of the writer's own, given the question and `told`."""
    return by_own_limits(
        known, question, spec, lambda: was_given(known, question, [question, *told])
    )


BIG = frozenset({"큰 거래"})
COUNTED = QueryResult(columns=["m0"], rows=[["95"]], scanned_bytes=0)


def said(question: str, spec: QuerySpec, *, rows=COUNTED, **more):
    """The answer to a question whose writer wrote this spec."""
    return answer(
        question, SNAPSHOT, client=FakeModel(spec.model_dump(mode="json")), model_id="m",
        run_sql=lambda *_: rows, today=date(2026, 9, 24), **more,
    )  # fmt: skip


@pytest.mark.parametrize(
    ("question", "word", "take", "later"),
    [
        ("큰 거래는 몇 건이야?", "큰 거래", "이렇게 보기", "큰 거래를 국가별로 보면?"),
        ("How many big sales are there?", "big sales", "Read it this way", "Big sales by country?"),
        (
            "大きな取引は何件ありますか?",
            "大きな取引",
            "この読み方にする",
            "大きな取引を国別に見ると?",
        ),
    ],
    ids=["ko", "en", "ja"],
)
def test_a_name_whose_rows_are_kept_from_a_number_no_one_gave_is_asked_with_it(
    question, word, take, later
):
    """ "Big orders", called another name of the amount and counted from 500 up: that count was
    given with a note, in each language (the review of 2026-12-27)."""
    got = said(question, from_500(word))
    assert (got.status, got.rows, got.sql) == ("needs_clarification", [], "")
    asking = got.clarification
    assert asking is not None and (asking.kind, asking.term) == ("term", word)
    assert asking.reads_as == "condition" and READ_AS not in [n.code for n in got.notes]
    [way] = asking.options
    assert (way.label, way.description) == (take, f"{word}: read so")
    # Taken, it is the person's own, and what comes after it is read by it, asked of no one.
    taught = term_from_option(asking, way, source="conversation:c", added_by="u")
    told = [{"term": taught.term, "meaning": taught.meaning}]
    assert said(question, from_500(word), answered=told).rows == [["95"]]
    by_place = [Dimension(table="dw.sales", column="country_cd", label="국가")]
    with following(before(from_500(word), question)):
        then = said(later, from_500(word, dimensions=by_place), rows=result_rows())
    assert then.status == "answered" and then.rows


def test_a_limit_said_earlier_in_the_conversation_is_not_the_writer_s():
    """In a question before, or by the answer this one goes on from."""
    question = "큰 거래만 세면?"
    assert said(question, from_500()).status == "needs_clarification"
    earlier = [{"question": "500 이상이면 큰 거래로 볼게", "summary": "네"}]
    assert said(question, from_500(), history=earlier).rows == [["95"]]
    for shown, status in ((from_500(), "answered"), (by_country(), "needs_clarification")):
        with following(before(shown, "금액이 큰 순으로 보면?")):
            assert said(question, from_500()).status == status


def test_a_limit_the_question_or_what_is_given_beside_it_writes_is_not_the_writer_s():
    assert limits(from_500()) == BIG
    for question in ("500 이상인 큰 거래는?", "Big sales, 500 or more?", "500以上の大きな取引は?"):
        assert limits(from_500(), question) == frozenset(), question
    # With what it is a number of in the same word.
    for question in (
        "약500GB 넘는 큰 거래는?",
        "Big sales over 500GB?",
        "約500GB超の大きな取引は?",
    ):
        assert limits(from_500(), question) == frozenset(), question
    for question in ("5000GB 넘는 큰 거래는?", "Big sales over 1,500GB?"):
        assert limits(from_500(), question) == BIG, question
    assert limits(from_500(), told=["큰 거래: 500 이상"]) == frozenset()
    # By a document's own words of it, and not by what the document says of another thing.
    for says, found in (
        ("A big sale is one of 500 or more.", ()),
        ("A tier has 500.", ("big sales",)),
    ):
        known = SNAPSHOT.model_copy()
        known._document_rules = [{"document": "d", "kind": "definition", "says": says}]
        assert limits(from_500("big sales"), "Big sales?", known) == frozenset(found), says
    # Of two ends, each is given or the writer's.
    between = from_500(op="between", value=["500", "900"])
    assert limits(between, "500에서 900 사이 큰 거래는?") == frozenset()
    assert limits(between) == limits(between, "500 이상인 큰 거래는?") == BIG
    # A share is written as the percentage it is.
    share = from_500(value="0.3")
    assert limits(share, "30% 이상인 큰 거래는?") == frozenset()
    assert limits(share, "30 이상인 큰 거래는?") == limits(share, "3% 이상인 큰 거래는?") == BIG


def test_a_number_given_in_words_or_in_another_unit_is_no_limit_of_the_writer_s():
    question = "오백 이상, 두 시간 넘은 큰 거래는?"

    def number(quote: str, value: float) -> Stated:
        return Stated(kind="number", quote=quote, value=value)

    # Listed by its value, it is the question's; so may this one be where one is held nowhere.
    assert limits(from_500(stated=[number("오백", 500)]), question) == frozenset()
    assert limits(from_500(stated=[number("두 시간", 2)]), question) == frozenset()
    assert limits(from_500(), question) == BIG
    # One the question does not write is no number of its.
    assert limits(from_500(stated=[number("육백", 500)]), question) == BIG
    # A number below 0 is said without its sign.
    cold = from_500(op="<", value="-70", stated=[number("영하 칠십 도", -70)])
    assert limits(cold, "영하 칠십 도 밑의 큰 거래는?") == frozenset()


def test_rows_kept_by_a_sign_a_value_or_a_day_are_kept_by_no_limit():
    for op in (">", ">=", "<", "<="):
        assert limits(from_500(op=op)) == BIG
        assert limits(from_500(op=op, value="0")) == frozenset()
    assert limits(from_500(op="=")) == limits(from_500(op="in", value=["500"])) == frozenset()
    [sales, *others] = SNAPSHOT.tables
    columns = [
        c.model_copy(update={"type": "date"}) if c.name == "payment_time" else c
        for c in sales.columns
    ]
    known = SNAPSHOT.model_copy(
        update={"tables": [sales.model_copy(update={"columns": columns}), *others]}
    )
    day = Condition(table="dw.sales", column="payment_time", op=">=", value="2026-09-01")
    recent = from_500("최근 거래", refers=PAID_AT, filters=[day])
    assert limits(recent, "최근 거래는?", known) == frozenset()


def test_one_or_more_of_what_is_counted_is_no_limit():
    """ "Customers" as whoever bought at all: there is one, or there is none."""
    count = Measure(table="dw.sales", aggregation="count_distinct", column="guid", label="고객")
    buyer = TermRef(table="dw.sales", column="guid")

    def counted(op: str, value: float) -> QuerySpec:
        kept = [MeasureCompare(measure=0, op=op, value=value)]
        return from_500("단골", refers=buyer, measures=[count], filters=[], compare=kept)

    for op, value in ((">=", 1), ("<", 1), (">", 0)):
        assert limits(counted(op, value), "단골은?") == frozenset(), (op, value)
    for op, value in ((">=", 3), (">", 1), ("<=", 1)):
        assert limits(counted(op, value), "단골은?") == {"단골"}, (op, value)
    # An amount of one or more is one its writer set.
    assert limits(from_500(value="1")) == BIG


def test_the_limit_is_of_the_word_that_its_writer_ties_to_what_the_rows_are_kept_by():
    # Wherever the spec keeps rows by it, and by nothing the word was not read as.
    [limit] = from_500().filters
    [count] = from_500().measures
    owned = count.model_copy(update={"filters": [limit]})
    assert limits(from_500(filters=[], measures=[owned])) == BIG
    assert limits(from_500(filters=[])) == limits(from_500(refers=KIND)) == frozenset()
    # The column's own name says nothing to keep rows by; a word that says more than it may.
    known = labelled(sales_amt="거래 금액")
    for word, found in (("금액", ()), ("거래 금액", ()), ("큰 금액", ("큰 금액",))):
        assert limits(from_500(word), f"{word}은?", known) == frozenset(found), word
    # Another word of the question is what they are kept for: recorded, or needing a rule.
    for words, found in (("알짜 고객", frozenset()), ("큰 거래", BIG)):
        record = [Restricting(words=words, by=["dw.sales.amt"])]
        assert limits(from_500(restricting=record)) == found, words
    [word] = from_500().assumed_terms
    rule = word.model_copy(update={"term": "알짜 고객", "needs_rule": True})
    for refers, found in ((AMOUNT, frozenset()), (KIND, BIG)):
        ruled = [word, rule.model_copy(update={"refers": [refers]})]
        assert limits(from_500().model_copy(update={"assumed_terms": ruled})) == found, refers


def test_what_was_given_is_read_only_for_a_word_that_may_be_kept_by_a_limit():
    def unread():
        raise AssertionError("read")

    needing = from_500().assumed_terms[0].model_copy(update={"needs_rule": True})
    for spec in (
        from_500().model_copy(update={"assumed_terms": []}),
        from_500().model_copy(update={"assumed_terms": [needing]}),
        from_500().model_copy(update={"answerable": False}),
        from_500(refers=TermRef(table="dw.sales")),
        from_500(filters=[]),
    ):
        assert by_own_limits(SNAPSHOT, "큰 거래는?", spec, unread) == frozenset()


def test_several_words_kept_by_limits_of_the_writer_s_are_asked_together():
    [big], [often] = from_500().assumed_terms, from_500("단골").assumed_terms
    spec = from_500().model_copy(update={"assumed_terms": [big, often]})
    found = limits(spec, "단골의 큰 거래는?")
    assert found == BIG | {"단골"}
    asked_for = person_said("단골의 큰 거래는?", None, None)
    asking = assumed_asked(SNAPSHOT, spec, None, asked_for, limited=found).clarify
    assert asking is not None and asking.options == []
    assert (asking.term, asking.reads_as) == ("큰 거래", "condition")
    assert asking.also == [AlsoAsked(term="단골", reads_as="condition")]
    # One only the reply said is read as any other name is.
    told = [{"term": "거래", "meaning": "단골의 큰 거래"}]
    replied = person_said("거래는?", None, told)
    assert unasked(SNAPSHOT, spec, told, replied, limited=found) == []


def test_a_word_only_a_reply_said_is_read_as_any_other_name_is():
    """What they had just explained, in their own words: they are not asked of those too."""
    spec = read_by("객단가", AMOUNT, WHO, measures=per_head())
    told = [{"term": "매출 지표", "meaning": "객단가를 말합니다"}]
    said = person_said("국가별 매출 지표는?", None, told)
    assert assumed_asked(SNAPSHOT, spec, told, said) is spec
    [note] = read_as(SNAPSHOT, spec, told, said)
    assert note.params["word"] == "객단가"
    # Said in the question too, now or before, it is asked.
    for question, history in (
        ("객단가는?", None),
        ("일본만 보면?", [{"question": "국가별 객단가는?"}]),
    ):
        said = person_said(question, history, told)
        assert assumed_asked(SNAPSHOT, spec, told, said).clarify is not None, question
    # Nor is one the person never wrote asked of them; unknown who wrote it, it is theirs.
    assert words_asked(SNAPSHOT, spec, person_said("국가별 매출은?", None, None)) == []
    assert words_asked(SNAPSHOT, spec, None) == [("객단가", "computed")]


def test_a_formula_the_answer_before_read_the_word_by_is_not_asked_again():
    spec = read_by("객단가", AMOUNT, WHO, measures=per_head())
    shown = by_country(measures=per_head())
    with following(before(shown, "국가별 객단가는?")):
        assert words_asked(SNAPSHOT, spec) == []
    # Said first now, of figures the answer before happened to show, it was read by none.
    with following(before(shown, "국가별 결제액과 결제자는?")):
        assert words_asked(SNAPSHOT, spec) == [("객단가", "computed")]


def test_a_word_its_writer_says_needs_a_rule_is_asked_as_what_it_was_read_as():
    """A reply to how a figure is computed is read as a formula, whoever saw it is one."""
    guess = read_by("객단가", AMOUNT, WHO).assumed_terms[0]
    for needs_rule in (True, None):
        rule = guess.model_copy(update={"needs_rule": needs_rule})
        spec = by_country(assumed_terms=[rule], measures=per_head())
        asking = assumed_asked(SNAPSHOT, spec, None, PER_HEAD).clarify
        assert asking is not None and asking.reads_as == "computed" and asking.options == []


def test_several_such_words_are_asked_together_each_as_what_it_was_read_as():
    formula = read_by("객단가", AMOUNT, WHO).assumed_terms[0]
    rows = kept_by("dw.sales.amt", "dw.sales.expt_yn")
    spec = rows.model_copy(
        update={"assumed_terms": [formula, *rows.assumed_terms], "measures": per_head()}
    )
    said = person_said("알짜 고객의 객단가는?", None, None)
    asking = assumed_asked(SNAPSHOT, spec, None, said).clarify
    assert asking is not None and asking.options == []
    assert (asking.term, asking.reads_as) == ("객단가", "computed")
    assert asking.also == [AlsoAsked(term="알짜 고객", reads_as="condition")]
    assert "'객단가', '알짜 고객'" in asking.question


def test_no_more_words_are_asked_at_once_than_a_reply_can_hold():
    words = [f"말{letter}" for letter in "가나다라마바사아자"]
    asking = assumed_asked(SNAPSHOT, guessed(*words), None).clarify
    assert asking is not None
    assert [asking.term, *(w.term for w in asking.also)] == words[:ASKED_TOGETHER]
    assert f"'{words[ASKED_TOGETHER - 1]}'" in asking.question
    assert words[ASKED_TOGETHER] not in asking.question


def test_a_reading_its_writer_said_nothing_of_is_offered_as_none():
    guess = read_by("객단가", AMOUNT, WHO).assumed_terms[0].model_copy(update={"meaning": " "})
    spec = by_country(assumed_terms=[guess], measures=per_head())
    asking = assumed_asked(SNAPSHOT, spec, None, PER_HEAD).clarify
    assert asking is not None and asking.options == [] and asking.reads_as == "computed"


def test_the_writer_says_of_each_guess_what_it_takes_to_read_it():
    for membership in (False, True):
        [tool] = [tool_spec(SNAPSHOT, membership=membership)["toolSpec"]["inputSchema"]["json"]]
        guess = tool["$defs"]["AssumedTerm"]
        assert {"needs_rule", "could_be"} <= set(guess["required"])
        assert guess["properties"]["needs_rule"]["type"] == "boolean"
        assert guess["properties"]["could_be"]["type"] == "array"
        assert not any("default" in guess["properties"][f] for f in ("needs_rule", "could_be"))
    # A spec kept from before it was asked is written out as it was.
    was = {"term": "큰 시장", "meaning": "m", "refers": [AMOUNT.model_dump(mode="json")]}
    assert AssumedTerm.model_validate(was).model_dump(mode="json") == was
