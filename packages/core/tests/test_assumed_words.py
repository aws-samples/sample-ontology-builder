"""A word the spec's writer tied to the data by its own guess is asked back before any
answer rests on it (query/assumed_words.py): what each such word means, in one question
back; once the person answered it in this conversation, or where the knowledge names it,
it is read as given. Synthetic knowledge; the model is a fake."""

import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from core.documents.evidence import GivenRule
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import TermKnowledge, TermRef, TextForm
from core.query.answer import answer
from core.query.asked_words import READER
from core.query.assumed_words import assumed_asked, person_said, unasked
from core.query.spec import AlsoAsked, AssumedTerm

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel, by_country, result_rows

AMOUNT = TermRef(table="dw.sales", column="amt")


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


def test_the_question_back_is_said_in_the_reader_s_language():
    token = READER.set("en")
    try:
        one = assumed_asked(SNAPSHOT, guessed("big markets"), None)
        two = assumed_asked(SNAPSHOT, guessed("big markets", "key countries"), None)
    finally:
        READER.reset(token)
    assert one.clarify.question.startswith("The knowledge does not define 'big markets'.")
    assert "'big markets', 'key countries'" in two.clarify.question
