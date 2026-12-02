"""A model request says the reader's language beside a question in another language than
Korean (asked_words.reader_payload): a prompt's rule alone was followed now and then
(2026-12-03: English questions asked back in Korean). A Korean question's request is as
it was."""

from datetime import date

from test_query_semantics import snapshot

from core.query.asked_words import READER, reader_payload
from core.query.intent import PAYLOAD_KEYS, question_payload


def _read_as(language):
    token = READER.set(language)
    try:
        return question_payload("q", snapshot([]), date(2026, 12, 3)), reader_payload()
    finally:
        READER.reset(token)


def test_a_question_in_another_language_is_sent_with_it():
    payload, said = _read_as("en")
    assert payload["reader_language"]["language"] == "English"
    assert "every word meant for the reader in English" in payload["reader_language"]["rule"]
    assert said == {"reader_language": payload["reader_language"]}
    assert "reader_language" in PAYLOAD_KEYS
    assert _read_as("ja")[0]["reader_language"]["language"] == "Japanese"


def test_a_korean_question_is_sent_as_it_was():
    payload, said = _read_as("ko")
    assert "reader_language" not in payload and said == {}
    assert _read_as("xx")[1] == {}
