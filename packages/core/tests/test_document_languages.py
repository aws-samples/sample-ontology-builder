"""A document is read into the project's base language: its pages' rules, its batches'
rules and schema, its graph's language tags. Korean's requests are the ones they were."""

import json

import pytest

from core.documents import extract, pages


def test_korean_requests_are_the_ones_they_were():
    assert pages.prompt_for("ko") == pages.prompt()
    assert extract.system_for("ko") == extract.system()
    assert extract.tool_spec("ko") == extract.tool_spec()


@pytest.mark.parametrize(
    ("language", "named", "said"), [("en", "English", "영어"), ("ja", "Japanese", "일본어")]
)
def test_another_base_language_is_said_in_every_rule_and_field(language, named, said):
    page = pages.prompt_for(language)
    assert "Korean" not in page and named in page
    system = extract.system_for(language)
    assert "in Korean" not in system and f"texts in {named}." in system
    schema = json.dumps(extract.tool_spec(language), ensure_ascii=False)
    assert "한국어" not in schema and said in schema
