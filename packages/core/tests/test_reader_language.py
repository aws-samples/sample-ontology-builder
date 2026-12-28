"""A model request says the reader's language beside a question in another language than
Korean (asked_words.reader_payload): a prompt's rule alone was followed now and then
(2026-12-03: English questions asked back in Korean). A Korean question's request is as
it was."""

from collections.abc import Iterator
from datetime import date
from functools import partial
from typing import Any

import pytest
from test_query_semantics import snapshot

from core.query import direct, intent, review, sparql
from core.query.asked_words import IN_READER_LANGUAGE, READER, reader_payload
from core.query.intent import PAYLOAD_KEYS, question_payload
from core.query.terms import HeldDraft, TermDraft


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


def _described(part: Any) -> Iterator[str]:
    """What a schema says of its fields, at any depth."""
    if isinstance(part, dict):
        if isinstance(said := part.get("description"), str):
            yield said
        part = list(part.values())
    if isinstance(part, list):
        for within in part:
            yield from _described(within)


SENT = {
    "a spec": intent.tool_spec,
    "a spec with a membership": partial(intent.tool_spec, membership=True),
    "a query of the graph": sparql.tool_spec,
    "a query written as SQL": direct.tool_spec,
    "a review": review._tool,
    "what a reply means": HeldDraft.model_json_schema,
}


@pytest.mark.parametrize("schema", SENT.values(), ids=SENT)
def test_no_field_asks_for_korean_of_a_reader_of_another_language(schema):
    """The request named the reader's language, and the schema sent with it asked for Korean: a
    question back, its options and what a word was read as."""
    said = [words for words in _described(schema()) if "한국어" in words]
    assert [words for words in said if IN_READER_LANGUAGE not in words] == []


def test_a_field_the_reader_sees_is_asked_in_their_language():
    spec, query = (
        tool()["toolSpec"]["inputSchema"]["json"] for tool in (intent.tool_spec, sparql.tool_spec)
    )
    seen = [
        *(
            spec["$defs"][part]["properties"][field]
            for part, field in (
                ("Measure", "label"),
                ("TopShare", "label"),
                ("Clarification", "question"),
                ("Option", "meaning"),
                ("AssumedTerm", "meaning"),
            )
        ),
        spec["properties"]["reason"],
        query["properties"]["reason"],
    ]
    assert all(IN_READER_LANGUAGE in field["description"] for field in seen)
    # A definition is kept in the language the person said it in, whatever the screen is in.
    meaning = TermDraft.model_json_schema()["properties"]["meaning"]
    assert "사용자가 그 뜻을 말한 언어로" in meaning["description"]
