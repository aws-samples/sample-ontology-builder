"""A word the spec's writer tied to the data by its own guess is asked back before any
answer rests on it (query/assumed_words.py): what each such word means, in one question
back; once the person answered it in this conversation, or where the knowledge names it,
it is read as given. Synthetic knowledge; the model is a fake."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path

from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import TermKnowledge, TermRef
from core.query.answer import answer
from core.query.asked_words import READER
from core.query.assumed_words import assumed_asked, unasked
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
