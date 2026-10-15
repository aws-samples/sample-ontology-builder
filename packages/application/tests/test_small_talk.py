"""small_talk: a question that is only a greeting or a thanks, in a language's own words,
replied to with a fixed reply; anything more is a question."""

import pytest

from application.questions.small_talk import REPLIES, WORDS, normalized, reply, small_talk


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("안녕", ("ko", "greeting")),
        (" 안녕!! ", ("ko", "greeting")),
        ("안녕하세요~", ("ko", "greeting")),
        ("감사합니다.", ("ko", "thanks")),
        ("Hi :)", ("en", "greeting")),
        ("Thank you!", ("en", "thanks")),
        ("\uff28\uff25\uff2c\uff2c\uff2f", ("en", "greeting")),  # full-width HELLO
        ("こんにちは。", ("ja", "greeting")),
        ("ありがとうございます", ("ja", "thanks")),
    ],
)
def test_a_greeting_or_a_thanks_alone_is_small_talk(text, found):
    assert small_talk(text) == found
    assert reply(text) == REPLIES[found[0]][found[1]]


@pytest.mark.parametrize(
    "text",
    [
        "안녕, 어제 매출은?",
        "안녕 매출",
        "매출?",
        "어제는?",
        "감사 대상 유저 수",
        "hi revenue",
        "thanks, and by country?",
        "네",
        "",
        "   ",
    ],
)
def test_anything_more_is_a_question(text):
    assert small_talk(text) is None and reply(text) is None


def test_every_word_is_its_own_normal_form_and_has_a_reply():
    for language, kinds in WORDS.items():
        for kind, words in kinds.items():
            assert kind in REPLIES[language]
            assert all(normalized(w) == w for w in words), (language, kind)


def test_selected_interface_language_overrides_the_greetings_language():
    assert reply("안녕하세요", "en") == REPLIES["en"]["greeting"]
    assert reply("hello", "ja") == REPLIES["ja"]["greeting"]
    assert reply("ありがとう", "ko") == REPLIES["ko"]["thanks"]
    assert reply("안녕, 매출을 알려줘", "en") is None
